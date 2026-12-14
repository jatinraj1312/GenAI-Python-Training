import hashlib
import io
import re
import secrets
import sqlite3
import unicodedata
from pathlib import Path
from uuid import UUID, uuid4, uuid5

from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.exceptions import BadRequest, Conflict, NotFound

from .delivery import Delivery, QueueUnavailable, recipients
from .generation import BUNDLE, SERVER_LOG
from .hr_access import named_login
from .hr_records import generated_ids, original_artifact
from .hr_store import audit
from .jobs import Jobs, StaleLetter, checked_review, review_revision
from .letters import TEMPLATE_LIMIT, check_template, render_letter, selected_letter
from .mailer import MailFailure, connection
from .models import FIELDS, InputError, Validation
from .reader import read_sheet
from .reports import REPORTS, load_json
from .validation import validate
from .workspace import overview, page_of

web = Blueprint("web", __name__)
SAMPLES = Path(__file__).resolve().parents[1] / "sample_data"
DEFAULT = (SAMPLES / "sample_template.txt").read_text(encoding="utf-8")
PAGE_SIZE = 50


def store() -> Jobs:
    return current_app.extensions["jobs"]


def delivery() -> Delivery:
    return current_app.extensions["delivery"]


@web.get("/healthz")
def health():
    return {"status": "ok"}


@web.route("/login", methods=["GET", "POST"])
def login():
    password = current_app.config["ACCESS_PASSWORD"]
    named=current_app.config["HR_NAMED"]
    if not (password or named) or session.get("authenticated"):
        return redirect(url_for("web.home"), 303)
    if request.method == "POST":
        if named and named_login(request.form.get("username","").strip().lower(),request.form.get("password","")):
            return redirect(url_for("hr.centre"),303)
        if not named and secrets.compare_digest(request.form.get("password", "").encode(), password.encode()):
            session.clear()
            session["authenticated"] = True
            return redirect(url_for("web.home"), 303)
        return render_template("login.html", error="That password did not match."), 403
    return render_template("login.html")


@web.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("web.login"), 303)


def compose(template: str = DEFAULT, error: str = "", *, key=None, draft=None, form_id=None):
    return render_template("compose.html", fields=FIELDS, editor=template, default=DEFAULT,
                           error=error, section="Prepare batch" if key else "New batch", key=key, draft=draft,
                           revision=review_revision(draft) if draft else None, form_id=form_id or uuid4().hex)


def intake_key(form_id: str) -> UUID:
    if not re.fullmatch(r"[a-f0-9]{32}", form_id):
        raise BadRequest("Invalid intake form. Open a new batch.")
    return uuid5(UUID(session["owner"][:32]), form_id)


@web.get("/")
def home():
    if g.hr_role in {"reviewer","reader"}:
        return redirect(url_for("hr.centre"),303)
    return overview()


@web.get("/jobs/new")
def new_job():
    form_id = request.args.get("form")
    if form_id:
        key = intake_key(form_id)
        try:
            store().owned(key, session["owner"])
        except NotFound:
            pass
        else:
            return redirect(url_for("web.prepare", key=key), 303)
    return compose(form_id=form_id)


@web.get("/samples/<kind>")
def sample(kind: str):
    choices = {"spreadsheet": "sample_employees.csv", "template": "sample_template.txt"}
    if kind not in choices:
        raise NotFound()
    return send_from_directory(SAMPLES, choices[kind], as_attachment=True)


def input_template(fallback: str = DEFAULT):
    template = request.form.get("template", fallback)
    custom = request.files.get("template_file")
    if custom and custom.filename:
        if Path(custom.filename).suffix.lower() != ".txt":
            raise InputError("The letter template must be a .txt file.")
        raw_template = custom.stream.read(TEMPLATE_LIMIT + 1)
        if len(raw_template) > TEMPLATE_LIMIT:
            raise InputError("Keep the template within 16 KiB.")
        try:
            template = raw_template.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise InputError("Save the template as UTF-8 plain text.") from None
    return check_template(template)


def input_sheet():
    uploaded = request.files.get("sheet")
    if not uploaded or not uploaded.filename:
        raise InputError("Select an employee spreadsheet before validating.")
    filename = re.split(r"[/\\]", uploaded.filename)[-1]
    if not filename or len(filename) > 160 or any(unicodedata.category(c) == "Cc" for c in filename):
        raise InputError("Rename the upload using a short, readable filename.")
    limit = current_app.config["UPLOAD_BYTES"]
    data = uploaded.stream.read(limit + 1)
    if len(data) > limit:
        raise InputError("The spreadsheet exceeds the file size limit.")
    source = {"sha256":hashlib.sha256(data).hexdigest(), "size":len(data),
              "format":Path(filename).suffix.lower()}
    return filename, data, source


@web.post("/jobs")
def create_job():
    cfg = current_app.config
    form_id = request.form.get("form_id")
    key = intake_key(form_id) if form_id else None
    if key:
        try:
            store().owned(key, session["owner"])
        except NotFound:
            pass
        else:
            return redirect(url_for("web.prepare", key=key), 303)
    try:
        template = input_template()
        filename, data, source = input_sheet()
        result = validate(*read_sheet(filename, data, cfg["MAX_ROWS"], cfg["ACCEPTED_TYPES"]))
    except InputError as error:
        return compose(request.form.get("template", DEFAULT)[:TEMPLATE_LIMIT], str(error), form_id=form_id), 422
    key = store().create(session["owner"], filename, result, template, source=source, key=key,actor=g.hr_actor)
    flash("Spreadsheet validated. Review the rows before generating documents.")
    return redirect(url_for("web.review", key=key), 303)


@web.route("/jobs/<uuid:key>/prepare", methods=["GET", "POST"])
def prepare(key):
    owner = session["owner"]
    revision = request.form.get("revision", "") if request.method == "POST" else None
    with store().reading(key, owner) as job:
        if (job / "published").is_dir():
            return redirect(url_for("web.results", key=key), 303)
        if (job / "generation.claim").exists():
            return redirect(url_for("web.review", key=key), 303)
        draft = load_json(job / "review.json") if revision is None else checked_review(job, revision)
    if request.method == "GET":
        return compose(draft["template"], key=key, draft=draft)
    changes = {}
    replacing = bool(request.files.get("sheet"))
    try:
        template = input_template(draft["template"])
        if replacing:
            filename, data, source = input_sheet()
            if draft.get("source") != source:
                cfg = current_app.config
                raw, warnings = read_sheet(filename, data, cfg["MAX_ROWS"], cfg["ACCEPTED_TYPES"])
                result = validate(raw, warnings, Validation.restore(draft["validation"]))
                changes.update(source=source, validation=result.serialize())
            if filename != draft["filename"]:
                changes["filename"] = filename
        elif draft.get("blocked") and request.form.get("keep_saved") != "yes":
            raise InputError("Choose a corrected roster or explicitly keep the saved roster.")
        if draft.get("blocked"):
            changes["blocked"] = False
        if template != draft["template"]:
            changes["template"] = template
    except InputError as error:
        if replacing and not draft.get("blocked"):
            store().update_inputs(key, owner, revision or "", {"blocked":True})
            with store().reading(key, owner) as job:
                draft = load_json(job / "review.json")
        return compose(request.form.get("template", draft["template"])[:TEMPLATE_LIMIT],
                       str(error), key=key, draft=draft), 422
    if changes:
        store().update_inputs(key, owner, revision or "", changes)
        with store().locked(key,owner) as job:
            audit(job,g.hr_actor,"roster.revalidated" if "validation" in changes else "batch.inputs.updated",
                  after=", ".join(sorted(changes)))
    return redirect(url_for("web.review", key=key), 303)


@web.get("/jobs/<uuid:key>")
def review(key):
    if g.hr_role=="reader":
        store().owned(key,session["owner"])
        return redirect(url_for("hr.centre",batch=key.hex),303)
    return review_page(key)


def review_page(key, edited: str | None = None, edit_error: str = "", status: int = 200):
    with store().reading(key, session["owner"]) as job:
        if (job / "published" / "manifest.json").is_file():
            return redirect(url_for("web.results", key=key), 303)
        data = load_json(job / "review.json")
        started = (job / "generation.claim").is_file()
    result = Validation.restore(data["validation"])
    if data.get("blocked"):
        return redirect(url_for("web.prepare", key=key), 303)
    selected_filter = request.args.get("filter", "all")
    if selected_filter not in {"all", "invalid"}:
        raise BadRequest("Choose All rows or Invalid only.")
    invalid_only = selected_filter == "invalid"
    rows = [r for r in result.rows if r.errors] if invalid_only else result.rows
    rows, page, pages = page_of(rows, PAGE_SIZE, request.args.get("page", 1, type=int))
    eligible = result.eligible
    employee = eligible[0].employee() if eligible else None
    preview = render_letter(selected_letter(data,employee)[0],employee) if employee else None
    mail = delivery().config
    policy = recipients(result.rows, mail) if mail.enabled else {}
    targets = [(r,policy[r.number]) for r in eligible if r.number in policy]
    available=current_app.extensions["hr_templates"].entries(session["owner"])
    existing=generated_ids(store(),session["owner"],omit_job=key)
    conflicts=sum(r.values["employee_id"].casefold() in existing for r in eligible)
    return render_template("review.html", key=key, filename=data["filename"], fields=FIELDS,
                           rows=rows, report=result.report(), section="Validation review",
                           preview=preview, invalid_only=invalid_only, page=page, pages=pages,
                           started=started, edit_error=edit_error,
                           letter=edited if edited is not None else data["template"],
                           saved_letter=data["template"], revision=review_revision(data), mail=mail.public(),
                           mail_checked=mail.dry or session.get("smtp_checked")==delivery().instance,
                           targets=targets, target_count=sum(not reason for _, reason in targets),hr_templates=available,
                           hr_has_rules=any(t["department"] or t["role"] for t in available),id_conflicts=conflicts), status


@web.post("/jobs/<uuid:key>/template")
def edit_letter(key):
    text = request.form.get("template", "")
    try:
        store().edit_template(key, session["owner"], text, request.form.get("revision"))
    except StaleLetter:
        return review_page(key, text[:TEMPLATE_LIMIT],
                           "The saved roster or letter changed. Your draft is below; compare it with the latest preview before saving again.", 409)
    except InputError as error:
        return review_page(key, text[:TEMPLATE_LIMIT], f"{error} The saved letter has not changed.", 422)
    with store().reading(key,session["owner"]) as job:
        audit(job,g.hr_actor,"letter.edited",after="Batch template saved")
    flash("Letter saved. Check the updated personalized preview before generating.")
    return redirect(url_for("web.review", key=key, filter=request.args.get("filter", "all"),
                            page=request.args.get("page", 1, type=int), _anchor="letter-proof"), 303)


@web.post("/jobs/<uuid:key>/process")
def process(key):
    owner = session["owner"]
    send = request.form.get("send_mail") == "yes"
    mail = delivery().config
    revision = request.form.get("revision")
    with store().reading(key, session["owner"]) as job:
        if (job / "published").is_dir():
            return redirect(url_for("web.results", key=key), 303)
        if send and (not revision or not mail.enabled or mail.problem):
            raise Conflict("A reviewed revision and a configured email mode are required to approve sending.")
        if send and not mail.dry and session.get("smtp_checked") != delivery().instance:
            raise Conflict("Check the SMTP connection in Session settings before approving live email.")
        if request.form.get("confirmed") != "yes":
            review = checked_review(job, revision)
            if review.get("blocked"):
                return redirect(url_for("web.prepare", key=key), 303)
            count = len(Validation.restore(review["validation"]).eligible)
            return render_template("confirm.html", key=key, action="process",
                                   revision=review_revision(review), send_mail=send,
                                   message=f"Generate onboarding documents for {count} eligible employees?"
                                   + (f" Approved email mode: {mail.mode}." if send else ""))
        generated = store().process(key, owner, revision, mail_mode=mail.mode if send else "",actor=g.hr_actor)
    if generated and send:
        try:
            delivery().queue(key, owner)
        except (OSError, sqlite3.Error, QueueUnavailable):
            SERVER_LOG.exception("Email queue initialization failed job=%s", key.hex)
            flash("Documents were published, but email setup failed. Open Email activity to resume.", "warning")
    return redirect(url_for("web.results", key=key), 303)


@web.post("/email/check")
def check_email():
    cfg = delivery().config
    session.pop("smtp_checked", None)
    message = cfg.problem
    if not cfg.enabled:
        message = "Automatic email is disabled by the workspace operator."
    elif not message and not cfg.dry:
        try:
            with connection(cfg) as smtp:
                if smtp.noop()[0] != 250:
                    raise MailFailure("The SMTP server did not confirm readiness.")
        except MailFailure as exc:
            message = str(exc)
    if message:
        flash(message, "warning")
    else:
        if not cfg.dry:
            session["smtp_checked"] = delivery().instance
        flash("Simulation configuration is ready; no connection made." if cfg.dry else
              "SMTP connection check passed. No message was sent.")
    return redirect(url_for("workspace.settings", _anchor="email-policy"), 303)


@web.post("/jobs/<uuid:key>/email")
def email_action(key):
    owner = session["owner"]
    store().owned(key, owner)
    if not delivery().config.dry and session.get("smtp_checked") != delivery().instance:
        raise Conflict("Check the SMTP connection in Session settings before dispatch.")
    action = request.form.get("action")
    if action not in {"resume", "retry", "resend"}:
        raise BadRequest("Choose a supported email action.")
    row = request.form.get("row", type=int)
    expected = request.form.get("attempt", type=int)
    if action != "resume" and (row is None or expected is None):
        raise BadRequest("Select an email and its current attempt.")
    if request.form.get("confirmed") != "yes":
        return render_template("confirm.html", key=key, action="email_action", mail_action=action,
                               row=row, attempt=expected, message=f"Confirm email action: {action}. "
                               "For a resend, first verify the previous submission with your provider.")
    try:
        delivery().queue(key, owner, row=None if action == "resume" else row, action=action, expected=expected or 0)
    except (OSError, sqlite3.Error, QueueUnavailable):
        SERVER_LOG.exception("Email queue unavailable job=%s", key.hex)
        flash("Email storage is unavailable. Refresh before retrying; your documents remain available.", "warning")
    else:
        flash("Email queue updated. Refresh Email activity for the outcome.")
    return redirect(url_for("web.results", key=key, _anchor="email-activity"), 303)


@web.post("/jobs/<uuid:key>/discard")
def discard(key):
    store().owned(key, session["owner"])
    if request.form.get("confirmed") != "yes":
        return render_template("confirm.html", key=key, action="discard",
                               message="Permanently remove this job and its downloads, and start over?")
    purged = store().discard(key, session["owner"])
    flash("Job removed. You can start a fresh upload." if purged else
          "Job access removed. Storage cleanup will retry after open downloads finish.")
    return redirect(url_for("web.home"), 303)


@web.get("/jobs/<uuid:key>/results")
def results(key):
    with store().reading(key, session["owner"]) as job:
        path = job / "published" / "manifest.json"
        if not path.is_file():
            return redirect(url_for("web.review", key=key), 303)
        manifest = load_json(path)
        try:
            mail_status = delivery().status(job, key, request.args.get("mail_page",1,type=int))
            if mail_status and not delivery().config.dry and session.get("smtp_checked") != delivery().instance:
                mail_status["can_send"] = False
            if mail_status and g.hr_role=="reader":
                mail_status["can_send"]=False
        except (OSError, sqlite3.Error):
            SERVER_LOG.exception("Email status unavailable job=%s", key.hex)
            mail_status = {"unavailable":True}
    documents, page, pages = page_of(manifest["documents"], PAGE_SIZE)
    return render_template("results.html", key=key, manifest=manifest, summary=manifest["summary"],
                           documents=documents, reports=REPORTS, section="Batch results", page=page, pages=pages,
                           mail_status=mail_status, email_enabled=delivery().config.enabled)


@web.get("/jobs/<uuid:key>/download/<item>")
def download(key, item):
    with store().reading(key, session["owner"]) as job:
        folder = job / "published"
        path = folder / "manifest.json"
        if not path.is_file():
            raise NotFound()
        if item in REPORTS:
            rel = "reports/" + item
        else:
            manifest = load_json(path)
            if item == "bundle" and manifest["bundle"]:
                rel = BUNDLE
            else:
                doc = next((d for d in manifest["documents"] if item==str(d["row"])), None)
                if doc is None:
                    raise NotFound()
                review=load_json(job/"review.json")
                row=next((r for r in Validation.restore(review["validation"]).rows if r.number==doc["row"]),None)
                if row is None:
                    raise Conflict("The original employee association is unavailable.")
                original=original_artifact(job,row,review,manifest,doc,missing_not_found=True)
                audit(job,g.hr_actor,"download.started",row.number,after="Initial letter")
                return send_file(io.BytesIO(original["body"].encode()),mimetype="text/plain",as_attachment=True,conditional=False,
                                 download_name=Path(doc["path"]).name)
        if rel is None or not (folder / rel).is_file():
            raise NotFound()
        result = send_from_directory(folder, rel, as_attachment=True, conditional=False)
        try:
            audit(job,g.hr_actor,"download.started",after=item)
        except (OSError, sqlite3.Error):
            result.close()
            raise
        return result
