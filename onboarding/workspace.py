import sqlite3
from datetime import UTC, datetime
from typing import TypeVar

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.exceptions import BadRequest, Gone, NotFound

from .catalog import Batch, select_batches
from .generation import SERVER_LOG
from .hr_records import records_in

workspace = Blueprint("workspace", __name__)
STATES = {"all": "All batches", "review": "Awaiting review", "published": "Published", "corrections": "With invalid rows"}
ORDERS = {"recent": "Latest activity", "oldest": "Oldest activity", "name": "Filename A to Z"}
T = TypeVar("T")


def page_of(items: list[T], size: int, default: int = 1) -> tuple[list[T], int, int]:
    pages = max(1, (len(items) + size - 1) // size)
    args = request.form if request.method == "POST" else request.args
    page = min(pages, max(1, args.get("page", default, type=int)))
    return items[(page-1)*size:page*size], page, pages


def batches() -> list[Batch]:
    return current_app.extensions["jobs"].catalog(session["owner"])


@workspace.app_template_filter("utc_time")
def utc_time(nanoseconds: int) -> str:
    return datetime.fromtimestamp(nanoseconds / 1e9, UTC).strftime("%d %b, %H:%M UTC")


def overview():
    active = select_batches(batches(), "all")
    pending = select_batches(active, "review")
    published = select_batches(active, "published")
    scope = request.args.get("scope", "all")
    if scope not in {"all", "review", "published"}:
        raise BadRequest("Choose a listed chart scope.")
    scoped = select_batches(active, scope)
    attention = next((b for b in active if b.status in {"partial", "failed"}), None) or next(iter(pending), None)
    return render_template("index.html", section="Overview", active_count=len(active), pending_count=len(pending),
                           published_count=len(published), documents=sum(b.documents for b in active),
                           recent=active[:5], attention=attention, scope=scope,
                           valid=sum(b.valid for b in scoped), invalid=sum(b.invalid for b in scoped),
                           blank=sum(b.blank for b in scoped))


@workspace.route("/batches", methods=["GET", "POST"])
def library():
    args = request.form if request.method == "POST" else request.args
    state, order = args.get("state", "all"), args.get("order", "recent")
    if state not in STATES or order not in ORDERS:
        raise BadRequest("Choose one of the listed batch filters or sort orders.")
    q = request.form.get("q", "").strip()
    if len(q) > 160:
        raise BadRequest("Limit the search to 160 characters.")
    found = select_batches(batches(), state, q, order)
    rows, page, pages = page_of(found, 10)
    return render_template("library.html", section="Batch library", rows=rows, count=len(found),
                           state=state, order=order, q=q, states=STATES, orders=ORDERS, page=page, pages=pages)


@workspace.get("/activity")
def inbox():
    items = select_batches(batches(), "all")
    through = session.get("read_through", 0)
    view = request.args.get("view", session.get("inbox_view", "all"))
    if view not in {"all", "unread"}:
        raise BadRequest("Choose All updates or Unread.")
    unread = [b for b in items if b.updated_ns > through]
    rows, page, pages = page_of(unread if view == "unread" else items, 10)
    mail_updates = {}
    reminders = {}
    show_reminders=session.get("hr_reminders")!="hide"
    today=datetime.now(UTC).date()
    store = current_app.extensions["jobs"]
    for batch in rows:
        if batch.published or show_reminders:
            try:
                with store.reading(batch.key, session["owner"]) as job:
                    if batch.published:
                        mail_updates[batch.key] = current_app.extensions["delivery"].status(job, batch.key, summary_only=True)
                    if show_reminders:
                        employees,_,_=records_in(job,batch.key,running=store.progress(batch.key) is not None)
                        reminders[batch.key]=sum(bool(r.tasks(today)) for r in employees)
            except (Gone, NotFound):
                continue
            except (OSError, sqlite3.Error):
                SERVER_LOG.exception("Batch activity temporarily unavailable job=%s", batch.key.hex)
                mail_updates[batch.key] = {"unavailable":True}
    return render_template("inbox.html", section="Activity inbox", rows=rows, through=through, view=view,
                           unread=len(unread), page=page, pages=pages, mail_updates=mail_updates, reminders=reminders)


@workspace.post("/activity/read")
def mark_read():
    current = batches()
    if current:
        session["read_through"] = max(b.updated_ns for b in current)
    flash("Current batch updates marked as read.")
    return redirect(url_for("workspace.inbox"), 303)


@workspace.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        density, view = request.form.get("density"), request.form.get("inbox_view")
        if density not in {"comfortable", "compact"} or view not in {"all", "unread"}:
            raise BadRequest("Choose a supported table density and inbox view.")
        session.update(density=density, inbox_view=view)
        flash("Session preferences saved.")
        return redirect(url_for("workspace.settings"), 303)
    return render_template("settings.html", section="Session settings", mail=current_app.extensions["delivery"].config.public())


@workspace.get("/resources")
def resources():
    return render_template("resources.html", section="Resource center")
