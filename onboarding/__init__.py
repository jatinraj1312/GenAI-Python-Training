import logging
import os
import secrets
from datetime import timedelta
from pathlib import Path

from flask import Flask, jsonify, redirect, render_template, request, session, url_for
from flask.sessions import SecureCookieSessionInterface, SessionMixin
from werkzeug.exceptions import BadRequest, HTTPException, RequestEntityTooLarge

from . import hr_access
from .hr_templates import TemplateLibrary
from .jobs import Jobs
from .letters import TEMPLATE_LIMIT
from .mailer import mail_environment
from .reports import PrivateFormatter


class WorkspaceCookies(SecureCookieSessionInterface):
    def should_set_cookie(self, app: Flask, session: SessionMixin) -> bool:
        # A late asset response must not overwrite session preferences saved by a subsequent POST.
        if not session.modified and request.endpoint in {"static", "web.health"}:
            return False
        return super().should_set_cookie(app, session)


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.session_interface = WorkspaceCookies()
    env = os.getenv("APP_ENV", "development")
    if env not in {"development", "production"}:
        raise ValueError("APP_ENV must be development or production.")
    production = env == "production"
    secret = os.getenv("SECRET_KEY")
    if production and (not secret or len(secret) < 32):
        raise ValueError("Production requires a random SECRET_KEY of at least 32 characters.")
    app.config.from_mapping(
        SECRET_KEY=secret or secrets.token_hex(32),
        ACCESS_PASSWORD=os.getenv("ACCESS_PASSWORD", ""),
        SESSION_COOKIE_NAME=os.getenv("SESSION_COOKIE_NAME", "session"),
        SESSION_COOKIE_SECURE=production, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
        UPLOAD_BYTES=int(os.getenv("MAX_UPLOAD_MIB", "2")) * 1024**2,
        MAX_ROWS=int(os.getenv("MAX_ROWS", "500")),
        ACCEPTED_TYPES={s.strip().lower() for s in os.getenv("ACCEPTED_TYPES", "csv,xlsx").split(",")},
        JOB_TTL=int(os.getenv("JOB_TTL_SECONDS", "3600")),
        JOB_CAPACITY=int(os.getenv("MAX_JOBS", "24")),
        HR_ACCOUNTS_FILE=os.getenv("HR_ACCOUNTS_FILE",""),
        HR_TEMPLATE_RETENTION_DAYS=int(os.getenv("HR_TEMPLATE_RETENTION_DAYS","30")),
        ANALYTICS_HISTORY_DAYS=int(os.getenv("ANALYTICS_HISTORY_DAYS", "30")),
        JOB_ROOT=os.getenv("JOB_ROOT") or Path(app.instance_path) / "jobs",
        MAX_FORM_PARTS=10, MAX_FORM_MEMORY_SIZE=128 * 1024,
        **mail_environment(),
    )
    if overrides:
        app.config.update(overrides)
    cfg = app.config
    if not cfg["ACCEPTED_TYPES"] or not cfg["ACCEPTED_TYPES"] <= {"csv", "xlsx"}:
        raise ValueError("ACCEPTED_TYPES must be a nonempty subset of csv,xlsx.")
    if min(cfg[k] for k in ("JOB_TTL", "JOB_CAPACITY", "MAX_ROWS", "UPLOAD_BYTES")) < 1:
        raise ValueError("Storage and upload limits must be positive.")
    cfg["MAX_CONTENT_LENGTH"] = cfg["UPLOAD_BYTES"] + 2 * TEMPLATE_LIMIT + 32_768
    root = Path(cfg["JOB_ROOT"]).resolve()
    if app.static_folder is not None and root.is_relative_to(Path(app.static_folder).resolve()):
        raise ValueError("JOB_ROOT must not be in the public static directory.")
    if not 0 <= cfg["ANALYTICS_HISTORY_DAYS"] <= 730:
        raise ValueError("ANALYTICS_HISTORY_DAYS must be between 0 and 730.")
    jobs = Jobs(root, cfg["JOB_TTL"], cfg["JOB_CAPACITY"], cfg["ANALYTICS_HISTORY_DAYS"])
    app.extensions["jobs"] = jobs
    if cfg["HR_ACCOUNTS_FILE"] and len(secret or (overrides or {}).get("SECRET_KEY") or "")<32:
        raise ValueError("Named workspaces require an explicitly configured stable SECRET_KEY of at least 32 characters.")
    if not 1<=cfg["HR_TEMPLATE_RETENTION_DAYS"]<=365:
        raise ValueError("HR_TEMPLATE_RETENTION_DAYS must be between 1 and 365.")
    hr_access.configure(app)
    retention=cfg["HR_TEMPLATE_RETENTION_DAYS"]*86400 if cfg["HR_NAMED"] else int(cfg["PERMANENT_SESSION_LIFETIME"].total_seconds())
    app.extensions["hr_templates"] = TemplateLibrary(root,retention)
    logger = logging.getLogger("onboarding.service")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(PrivateFormatter("%(asctime)sZ %(levelname)s %(message)s"))
        logger.addHandler(handler)
        logger.propagate = False
    logger.setLevel(logging.INFO)
    from .analytics_web import analytics
    from .delivery import Delivery
    from .hr_web import hr
    from .routes import web
    from .workspace import workspace
    app.register_blueprint(web)
    app.register_blueprint(workspace)
    app.register_blueprint(analytics)
    app.register_blueprint(hr)
    app.extensions["delivery"] = Delivery(app, jobs)

    @app.before_request
    def protect():
        if request.endpoint == "static":
            return None
        jobs.sweep()
        if request.endpoint == "web.health":
            return None
        admitted = hr_access.establish()
        if "owner" not in session:
            session.permanent = True
            session["owner"] = secrets.token_hex(32)
            session["csrf"] = secrets.token_hex(32)
        if not admitted and request.endpoint != "web.login":
            if request.endpoint == "analytics.data":
                return jsonify(error="Sign in to this workspace before requesting analytics."), 401
            return redirect(url_for("web.login"), 303)
        if request.method == "POST":
            token = request.form.get("csrf", "")
            if not secrets.compare_digest(session["csrf"].encode(), token.encode()):
                raise BadRequest("This form expired or could not be verified. Reload and try again.")
        hr_access.enforce_legacy_scope()
        return None

    @app.after_request
    def headers(response):
        response.headers.update({
            "Cache-Control": "private, no-cache" if request.endpoint == "static" and response.status_code in {200, 304}
                             else "no-store, private", "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                                       "form-action 'self'; object-src 'none'",
        })
        if cfg["SESSION_COOKIE_SECURE"]:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        message = error.description
        if error.code == 404:
            message = "This item is unavailable in this session. It may have expired or been removed."
        elif isinstance(error, RequestEntityTooLarge):
            message = "The upload exceeded the request limit. Choose a smaller spreadsheet or template."
        if request.endpoint == "analytics.data":
            return jsonify(error=message), error.code
        response = error.get_response()
        response.set_data(render_template("error.html", code=error.code, message=message))
        response.content_type = "text/html; charset=utf-8"
        return response

    @app.errorhandler(Exception)
    def unexpected(error):
        logger.exception("Request failed endpoint=%s job=%s", request.endpoint, (request.view_args or {}).get("key", "-"))
        if request.endpoint == "analytics.data":
            return jsonify(error="The reporting request could not be completed."), 500
        return render_template("error.html", code=500,
                               message="The operation could not be completed. Start a new job or contact the operator."), 500

    @app.cli.command("clean-jobs")
    def clean_jobs():
        """Remove expired private jobs from this instance."""
        print(f"Removed {jobs.sweep(force=True)} expired job(s).")
        app.extensions["hr_templates"].prune()

    return app
