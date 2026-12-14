import re
import secrets
import unicodedata
from pathlib import Path

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.exceptions import BadRequest, NotFound

from .generation import BUNDLE
from .jobs import Jobs, StaleLetter, checked_review
from .letters import TEMPLATE_LIMIT, check_template, letter_revision, render_letter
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


@web.get("/healthz")
def health():
    return {"status": "ok"}


@web.route("/login", methods=["GET", "POST"])
def login():
    password = current_app.config["ACCESS_PASSWORD"]
    if not password or session.get("authenticated"):
        return redirect(url_for("web.home"), 303)
    if request.method == "POST":
        if secrets.compare_digest(request.form.get("password", "").encode(), password.encode()):
            session.clear()
            session["authenticated"] = True
            return redirect(url_for("web.home"), 303)
        return render_template("login.html", error="That password did not match."), 403
    return render_template("login.html")


@web.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("web.login"), 303)


def compose(template: str = DEFAULT, error: str = ""):
    return render_template("compose.html", fields=FIELDS, editor=template, default=DEFAULT,
                           error=error, section="New batch")


@web.get("/")
def home():
    return overview()


@web.get("/jobs/new")
def new_job():
    return compose()


@web.get("/samples/<kind>")
def sample(kind: str):
    choices = {"spreadsheet": "sample_employees.csv", "template": "sample_template.txt"}
    if kind not in choices:
        raise NotFound()
    return send_from_directory(SAMPLES, choices[kind], as_attachment=True)


@web.post("/jobs")
def create_job():
    cfg = current_app.config
    template = request.form.get("template", DEFAULT)
    try:
        uploaded = request.files.get("sheet")
        if not uploaded or not uploaded.filename:
            raise InputError("Select an employee spreadsheet before validating.")
        filename = re.split(r"[/\\]", uploaded.filename)[-1]
        if not filename or len(filename) > 160 or any(unicodedata.category(c) == "Cc" for c in filename):
            raise InputError("Rename the upload using a short, readable filename.")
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
        template = check_template(template)
        data = uploaded.stream.read(cfg["UPLOAD_BYTES"] + 1)
        if len(data) > cfg["UPLOAD_BYTES"]:
            raise InputError("The spreadsheet exceeds the file size limit.")
        result = validate(*read_sheet(filename, data, cfg["MAX_ROWS"], cfg["ACCEPTED_TYPES"]))
    except InputError as error:
        return compose(template[:TEMPLATE_LIMIT], str(error)), 422
    key = store().create(session["owner"], filename, result, template)
    flash("Spreadsheet validated. Review the rows before generating documents.")
    return redirect(url_for("web.review", key=key), 303)


@web.get("/jobs/<uuid:key>")
def review(key):
    return review_page(key)


def review_page(key, edited: str | None = None, edit_error: str = ""):
    with store().reading(key, session["owner"]) as job:
        if (job / "published" / "manifest.json").is_file():
            return redirect(url_for("web.results", key=key), 303)
        data = load_json(job / "review.json")
        started = (job / "generation.claim").is_file()
    result = Validation.restore(data["validation"])
    selected_filter = request.args.get("filter", "all")
    if selected_filter not in {"all", "invalid"}:
        raise BadRequest("Choose All rows or Invalid only.")
    invalid_only = selected_filter == "invalid"
    rows = [r for r in result.rows if r.errors] if invalid_only else result.rows
    rows, page, pages = page_of(rows, PAGE_SIZE, request.args.get("page", 1, type=int))
    eligible = result.eligible
    preview = render_letter(data["template"], eligible[0].employee()) if eligible else None
    return render_template("review.html", key=key, filename=data["filename"], fields=FIELDS,
                           rows=rows, report=result.report(), section="Validation review",
                           preview=preview, invalid_only=invalid_only, page=page, pages=pages,
                           started=started, edit_error=edit_error,
                           letter=edited if edited is not None else data["template"],
                           saved_letter=data["template"], revision=letter_revision(data["template"]))


@web.post("/jobs/<uuid:key>/template")
def edit_letter(key):
    text = request.form.get("template", "")
    try:
        store().edit_template(key, session["owner"], text, request.form.get("revision"))
    except StaleLetter:
        return review_page(key, text[:TEMPLATE_LIMIT],
                           "Another tab saved a different letter. Your draft is below; compare it with the latest preview before saving again."), 409
    except InputError as error:
        return review_page(key, text[:TEMPLATE_LIMIT], f"{error} The saved letter has not changed."), 422
    flash("Letter saved. Check the updated personalized preview before generating.")
    return redirect(url_for("web.review", key=key, filter=request.args.get("filter", "all"),
                            page=request.args.get("page", 1, type=int), _anchor="letter-proof"), 303)


@web.post("/jobs/<uuid:key>/process")
def process(key):
    with store().reading(key, session["owner"]) as job:
        if request.form.get("confirmed") != "yes":
            review = checked_review(job, request.form.get("revision"))
            count = len(Validation.restore(review["validation"]).eligible)
            return render_template("confirm.html", key=key, action="process",
                                   revision=letter_revision(review["template"]),
                                   message=f"Generate onboarding documents for {count} eligible employees?")
        store().process(key, session["owner"], request.form.get("revision"))
    return redirect(url_for("web.results", key=key), 303)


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
    documents, page, pages = page_of(manifest["documents"], PAGE_SIZE)
    return render_template("results.html", key=key, manifest=manifest, summary=manifest["summary"],
                           documents=documents, reports=REPORTS, section="Batch results", page=page, pages=pages)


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
                rel = next((d["path"] for d in manifest["documents"] if item == str(d["row"])), None)
        if rel is None or not (folder / rel).is_file():
            raise NotFound()
        return send_from_directory(folder, rel, as_attachment=True, conditional=False)
