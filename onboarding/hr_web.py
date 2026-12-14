import io
import tempfile
from collections import Counter, defaultdict
from contextlib import ExitStack, closing
from datetime import UTC, date, datetime
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.exceptions import BadRequest, Conflict, NotFound

from . import hr_store, hr_workflow
from .delivery import DB as MAIL_DB
from .delivery import connect as mail_connect
from .generation import document_path
from .hr_access import change_role, members, require
from .hr_audit import audit_page
from .hr_records import artifact, iso_ns, locate, records_in, workspace_records
from .hr_reporting import department_data, export_tables
from .hr_templates import clean, managed_letter, snapshot
from .letters import render_letter
from .models import FIELDS, Employee, Validation
from .reports import load_json
from .workspace import page_of

hr = Blueprint("hr", __name__, url_prefix="/hr")
MANAGE = ("admin", "manager", "owner")
STATES = (
    "Ready",
    "Duplicate hold",
    "Invalid",
    "Blocked",
    "Processing",
    "Failed",
    "Pending review",
    "Rejected",
    "Completed",
)


def store():
    return current_app.extensions["jobs"]


def library():
    return current_app.extensions["hr_templates"]


def owner():
    return session["owner"]


def assigned():
    return g.hr_actor if g.hr_role == "reviewer" else None


def all_records():
    return workspace_records(store(), owner(), assigned())


def key_value(value):
    try:
        return UUID(value)
    except (ValueError, TypeError):
        raise BadRequest("Invalid batch reference.") from None


def filters():
    args = request.form if request.method == "POST" else request.args
    result = {
        k: clean(args.get(k, ""), 160, k)
        for k in (
            "q",
            "department",
            "state",
            "start",
            "end",
            "issue",
            "sort",
            "batch",
            "task",
        )
    }
    if result["state"] and result["state"] not in STATES:
        raise BadRequest("Unknown onboarding status.")
    if result["issue"] not in {"", "error", "warning", "duplicate"} or result[
        "sort"
    ] not in {"", "name", "employee_id", "joining_date", "updated"}:
        raise BadRequest("Unknown issue filter or order.")
    if result["task"] not in {"", "open", "upcoming", "overdue"}:
        raise BadRequest("Unknown task filter.")
    for k in ("start", "end"):
        if result[k]:
            try:
                if date.fromisoformat(result[k]).isoformat() != result[k]:
                    raise ValueError
            except ValueError:
                raise BadRequest("Use ISO dates for the joining-date range.") from None
    if result["start"] and result["end"] and result["end"] < result["start"]:
        raise BadRequest("End date must not precede start date.")
    if result["batch"]:
        result["batch"] = str(key_value(result["batch"]))
    return result


def selected(records, f):
    result = []
    today = datetime.now(UTC).date()
    for r in records:
        v = r.row.values
        if (
            f["batch"]
            and str(r.key) != f["batch"]
            or f["department"]
            and v["department"].casefold() != f["department"].casefold()
        ):
            continue
        if f["state"] and r.state != f["state"]:
            continue
        if (f["start"] or f["end"]) and (
            "joining_date" in r.row.errors
            or f["start"]
            and v["joining_date"] < f["start"]
            or f["end"]
            and v["joining_date"] > f["end"]
        ):
            continue
        if f["q"] and not any(
            f["q"].casefold() in t.casefold() for t in (*v.values(), r.state)
        ):
            continue
        if f["issue"] and not any(
            i["level"] == f["issue"] or f["issue"] == "duplicate" and i.get("kind")
            for i in r.issues
        ):
            continue
        tasks = r.tasks(today)
        if (
            f["task"] == "open"
            and not tasks
            or f["task"] == "upcoming"
            and "Joining within 7 days" not in tasks
            or f["task"] == "overdue"
            and "Joining date has passed" not in tasks
        ):
            continue
        result.append(r)
    sort = f["sort"] or "name"
    return sorted(
        result,
        key=lambda r: (
            r.updated if sort == "updated" else r.row.values[sort].casefold(),
            r.key.hex,
            r.row.number,
        ),
        reverse=sort == "updated",
    )


def confirmation(message):
    if request.form.get("confirmed") != "yes":
        return render_template(
            "hr/confirm.html", section="Confirm action", message=message
        )
    return None


def where(key, n):
    return redirect(url_for("hr.employee", key=key, n=n), 303)


@hr.get("/batches/<uuid:key>/progress")
def batch_progress(key):
    require(*MANAGE, "reader")
    with store().reading(key, owner()) as job:
        progress = store().progress(key)
        if progress is not None:
            return {**progress, "state": "processing"}
        path = job / "published" / "manifest.json"
        if path.is_file():
            s = load_json(path)["summary"]
            return {
                "total": s["valid_records"],
                "written": s["generated_documents"],
                "failed": s["failed_records"],
                "state": s["status"],
            }
        val = Validation.restore(load_json(job / "review.json")["validation"])
        return {
            "total": len(val.eligible),
            "written": 0,
            "failed": 0,
            "state": "interrupted" if (job / "generation.claim").exists() else "ready",
        }


@hr.route("", methods=["GET", "POST"])
def centre():
    records = all_records()
    f = filters()
    if f["batch"]:
        store().owned(key_value(f["batch"]), owner())
        if assigned() is not None and not any(
            str(r.key) == f["batch"] for r in records
        ):
            raise NotFound()
    rows = selected(records, f)
    counts = Counter(r.state for r in rows)
    view = request.values.get("view", "employees")
    if view not in {"employees", "quality", "departments", "reminders"}:
        raise BadRequest("Unknown HR view.")
    departments, joining, completions = (
        department_data(rows) if view == "departments" else ([], [], [])
    )
    today = datetime.now(UTC).date()
    display = (
        [r for r in rows if r.issues]
        if view == "quality"
        else ([r for r in rows if r.tasks(today)] if view == "reminders" else rows)
    )
    subset, page, pages = page_of(display, 25)
    return render_template(
        "hr/centre.html",
        section="HR command centre",
        view=view,
        f=f,
        records=subset,
        counts=counts,
        total=len(rows),
        generated=sum(bool(r.version) for r in rows),
        today=today,
        matched=len(display),
        groups=departments,
        months=joining,
        completions=completions,
        states=STATES,
        dept_names=sorted(
            {r.row.values["department"] for r in records if r.row.values["department"]}
        ),
        errors=sum(i["level"] == "error" for r in rows for i in r.issues),
        warnings=sum(i["level"] == "warning" for r in rows for i in r.issues),
        duplicates=sum(any(i.get("kind") for i in r.issues) for r in rows),
        page=page,
        pages=pages,
        manage=g.hr_role in MANAGE,
    )


@hr.post("/reminders")
def preferences():
    value = request.form.get("visibility")
    if value not in {"show", "hide"}:
        raise BadRequest("Choose a reminder preference.")
    session["hr_reminders"] = value
    return redirect(url_for("hr.centre", view="reminders"), 303)


@hr.route("/validation/<fmt>", methods=["POST"])
def validation_export(fmt):
    if fmt not in {"csv", "xlsx"}:
        raise NotFound()
    data = [
        (
            "Batch",
            "Row",
            "Employee ID",
            "Name",
            "Department",
            "Severity",
            "Field",
            "Correction",
        )
    ]
    f = filters()
    rows = selected(all_records(), f)
    for r in rows:
        for issue in r.issues:
            if f["issue"] and not (
                issue["level"] == f["issue"]
                or f["issue"] == "duplicate"
                and issue.get("kind")
            ):
                continue
            data.append(
                (
                    r.key.hex,
                    r.row.number,
                    r.row.values["employee_id"],
                    r.row.values["name"],
                    r.row.values["department"],
                    issue["level"],
                    issue["field"],
                    issue["message"],
                )
            )
    stats = [
        ("Measure", "Count"),
        ("Records checked", len(rows)),
        ("Field-valid rows", sum(not r.row.errors for r in rows)),
        ("Invalid rows", sum(bool(r.row.errors) for r in rows)),
        (
            "Duplicate candidates",
            sum(any(i.get("kind") for i in r.issues) for r in rows),
        ),
        ("Exported errors", sum(line[5] == "error" for line in data[1:])),
        ("Exported warnings", sum(line[5] == "warning" for line in data[1:])),
    ]
    return export_tables(
        fmt, "validation-issues", [("Validation issues", data), ("Summary", stats)]
    )


@hr.post("/departments/<fmt>")
def department_export(fmt):
    if fmt not in {"csv", "xlsx"}:
        raise NotFound()
    groups, months, completed = department_data(selected(all_records(), filters()))
    data = [
        (
            "Department",
            "Employees",
            "Documents",
            "Invalid",
            "Failed writes",
            "Pending review",
            "Completed",
            "Attempted",
            "Write success (%)",
        )
    ]
    data.extend(
        (
            name,
            d["total"],
            d["documents"],
            d["Invalid"],
            d["Failed"],
            d["Pending review"],
            d["Completed"],
            d["attempted"],
            round(100 * d["documents"] / d["attempted"], 1) if d["attempted"] else None,
        )
        for name, d in groups
    )
    return export_tables(
        fmt,
        "department-outcomes",
        [
            ("Departments", data),
            ("Joining months", [("Month", "Employees"), *months]),
            ("Completion months", [("Month", "Employees"), *completed]),
        ],
    )


@hr.get("/employees/<uuid:key>/<int:n>")
def employee(key, n):
    rec = next((r for r in all_records() if r.key == key and r.row.number == n), None)
    if not rec:
        raise NotFound()
    with store().reading(key, owner()) as job:
        _, review, manifest = locate(job, key, n, assigned())
        with hr_store.sidecar(job) as db:
            history = (
                [
                    dict(e)
                    for e in db.execute(
                        "SELECT * FROM events WHERE rownum=? ORDER BY id DESC", (n,)
                    )
                ]
                if db
                else []
            )
        history.append(
            {
                "at": iso_ns((job / "owner").stat().st_mtime_ns),
                "actor": review.get("actor", "batch processor"),
                "action": "roster.received",
                "before_value": "",
                "after_value": f"Source row {n}",
                "result": "ok",
            }
        )
        if manifest and n in manifest["_document_rows"]:
            history.append(
                {
                    "at": manifest["summary"]["processed_at"],
                    "actor": manifest.get("actor", "batch processor"),
                    "action": "document.generated",
                    "before_value": "",
                    "after_value": "Initial letter",
                    "result": "ok",
                }
            )
        elif manifest and rec.state == "Failed":
            history.append(
                {
                    "at": manifest["summary"]["processed_at"],
                    "actor": manifest.get("actor", "batch processor"),
                    "action": "document.write",
                    "before_value": "",
                    "after_value": "Initial letter could not be written",
                    "result": "failed",
                }
            )
        if (job / MAIL_DB).is_file():
            with closing(mail_connect(job)) as db:
                history.extend(
                    {
                        "at": e["finished"] or e["started"],
                        "actor": "email dispatcher",
                        "action": "email.attempt",
                        "before_value": "",
                        "after_value": f"attempt {e['seq']}",
                        "result": e["status"],
                    }
                    for e in db.execute(
                        "SELECT started,finished,seq,status FROM attempts WHERE rownum=?",
                        (n,),
                    )
                )
        reviewers = [name for name, role, _ in members() if role == "reviewer"]
    return render_template(
        "hr/employee.html",
        section="Employee detail",
        r=rec,
        history=sorted(history, key=lambda e: e["at"], reverse=True),
        fields=FIELDS,
        choices=library().entries(owner())
        if g.hr_role in MANAGE and rec.state in {"Failed", "Rejected"}
        else [],
        manage=g.hr_role in MANAGE,
        can_review=g.hr_role in {"admin", "manager", "reviewer"},
        reviewers=reviewers,
        today=datetime.now(UTC).date(),
    )


@hr.post("/employees/<uuid:key>/<int:n>/<action>")
def update(key, n, action):
    token = request.form.get("token", "")
    if action == "decision":
        require("admin", "manager", "reviewer")
    else:
        require(*MANAGE)
    with store().reading(key, owner()) as job:
        rec, _, _ = locate(job, key, n, assigned())
    if action not in {
        "decision",
        "assign",
        "correct",
        "exclude",
        "distinct",
        "restore",
        "retry",
    }:
        raise NotFound()
    confirm = confirmation(
        f"Confirm {action} for employee row {n}? Existing document versions will be retained."
    )
    if confirm is not None:
        return confirm
    if action == "decision":
        hr_workflow.decide(
            store(),
            owner(),
            g.hr_actor,
            key,
            n,
            token,
            request.form.get("decision", ""),
            request.form.get("reason", ""),
            assigned(),
        )
    elif action == "assign":
        name = request.form.get("assignee", "")
        if not current_app.config["HR_NAMED"] or (
            name
            and name not in {user for user, role, _ in members() if role == "reviewer"}
        ):
            raise BadRequest("Select a reviewer in this named workspace.")
        hr_workflow.assign(store(), owner(), g.hr_actor, key, n, token, name)
    elif action in {"correct", "exclude"}:
        choice = None
        if request.form.get("template_choice"):
            t = next(
                (
                    t
                    for t in library().entries(owner())
                    if str(t["id"]) == request.form["template_choice"]
                ),
                None,
            )
            if not t:
                raise NotFound()
            choice = (t["body"], f"{t['name']} v{t['version']}")
        hr_workflow.correct(
            store(),
            owner(),
            g.hr_actor,
            key,
            n,
            token,
            request.form,
            exclude=action == "exclude",
            chosen_template=choice,
        )
    elif action == "restore":
        hr_workflow.restore(
            store(),
            owner(),
            g.hr_actor,
            key,
            n,
            token,
            request.form.get("version", 0, type=int),
        )
    elif action == "retry":
        if not hr_workflow.retry_rows(store(), owner(), g.hr_actor, key, [n]):
            raise Conflict(
                "Retry blocked by a conflicting employee ID. No new document was created."
            )
    else:
        with store().owner_lock(owner()), store().locked(key, owner()) as job:
            signature = request.form.get("signature", "")
            rec = next(
                (r for r in all_records() if r.key == key and r.row.number == n), None
            )
            if (
                not rec
                or rec.token != token
                or not any(
                    i.get("signature") == signature
                    and not i.get("hard")
                    and i.get("kind") != "Employee ID"
                    for i in rec.issues
                )
            ):
                raise Conflict(
                    "This conflict changed or cannot be dismissed. Review it again."
                )
            with hr_store.sidecar(job, write=True) as db:
                db.execute(
                    "INSERT INTO resolutions VALUES(?,?,?)",
                    (signature, hr_store.now(), g.hr_actor),
                )
                hr_store.log(
                    db, g.hr_actor, "conflict.distinct", n, after="Reviewed; not merged"
                )
    flash("Employee workflow updated.")
    return where(key, n)


@hr.get("/employees/<uuid:key>/<int:n>/versions/<int:v>")
def version(key, n, v):
    with store().reading(key, owner()) as job:
        r, review, manifest = locate(job, key, n, assigned())
        doc = artifact(job, r, review, manifest, v)
        if request.args.get("download") == "1":
            hr_store.audit(
                job, g.hr_actor, "document.download.started", n, after=f"v{v}"
            )
            return send_file(
                io.BytesIO(doc["body"].encode()),
                mimetype="text/plain",
                as_attachment=True,
                download_name=document_path(n, Employee(**doc["fields"])).name,
            )
    return render_template(
        "hr/document.html", section="Document preview", r=r, doc=doc, v=v
    )


@hr.post("/selected")
def bulk():
    action = request.form.get("action")
    if action not in {"zip", "retry"}:
        raise BadRequest("Choose a bulk action.")
    if action == "retry":
        require(*MANAGE)
    values = request.form.getlist("rows")
    if (
        not values
        or len(values) > min(1000, current_app.config["MAX_ROWS"])
        or len(set(values)) != len(values)
    ):
        raise BadRequest(
            "Choose distinct employee rows within the configured selection limit."
        )
    grouped = defaultdict(list)
    for text in values:
        try:
            key, num, ver = text.split(":")
            k, n, v = UUID(key), int(num), int(ver)
            if n < 1 or v < 0 or any(previous == n for previous, _ in grouped[k]):
                raise ValueError
            grouped[k].append((n, v))
        except ValueError:
            raise BadRequest("Invalid employee selection.") from None
    if action == "retry":
        if len(grouped) != 1:
            raise BadRequest("Retry failed employees one batch at a time.")
        key, pairs = next(iter(grouped.items()))
        with store().reading(key, owner()):
            confirm = confirmation(f"Retry {len(pairs)} selected failed documents?")
        if confirm is not None:
            return confirm
        count = hr_workflow.retry_rows(
            store(), owner(), g.hr_actor, key, [n for n, _ in pairs]
        )
        flash(
            f"Recovered {count} of {len(pairs)} selected records. Existing letters were not regenerated."
        )
        return redirect(url_for("hr.centre", batch=key.hex), 303)
    with ExitStack() as cleanup:
        stream = cleanup.enter_context(
            tempfile.SpooledTemporaryFile(max_size=2 * 1024**2, mode="w+b")
        )
        with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
            for key, pairs in grouped.items():
                with store().locked(key, owner()) as job:
                    rows, review, manifest = records_in(job, key, assignee=assigned())
                    by_num = {r.row.number: r for r in rows}
                    for n, v in pairs:
                        if n not in by_num:
                            raise NotFound()
                        if by_num[n].version != v or not v:
                            raise Conflict(
                                "A selected document changed or is not available."
                            )
                        doc = artifact(job, by_num[n], review, manifest, v)
                        name = document_path(n, Employee(**doc["fields"])).as_posix()
                        archive.writestr(
                            f"batch_{key.hex}/{name}", doc["body"].encode()
                        )
        for key, pairs in grouped.items():
            with (
                store().locked(key, owner()) as job,
                hr_store.sidecar(job, write=True) as db,
            ):
                for n, v in pairs:
                    if (
                        assigned() is not None
                        and hr_store.metadata(db, n)["assignee"] != assigned()
                    ):
                        raise NotFound()
                    hr_store.log(
                        db, g.hr_actor, "selection.download.started", n, after=f"v{v}"
                    )
        stream.seek(0)
        response = send_file(
            stream,
            as_attachment=True,
            download_name="selected-onboarding.zip",
            mimetype="application/zip",
        )
        cleanup.pop_all()  # Werkzeug's response now owns the file.
    return response


@hr.get("/templates")
def templates():
    require(*MANAGE, "reader")
    return render_template(
        "hr/templates.html",
        section="Template library",
        entries=library().entries(owner(), archived=True),
        manage=g.hr_role in MANAGE,
    )


@hr.route("/templates/edit", defaults={"tid": 0}, methods=["GET", "POST"])
@hr.route("/templates/<int:tid>", methods=["GET", "POST"])
def template_edit(tid):
    require(*MANAGE, "reader")
    hist = library().history(owner(), tid) if tid else []
    entry: dict = (
        hist[0]
        if hist
        else {"name": "", "body": "", "department": "", "role": "", "version": 0}
    )
    preview = None
    if request.method == "POST":
        require(*MANAGE)
        action = request.form.get("action", "save")
        if action == "preview":
            entry = {
                **entry,
                **{
                    k: request.form.get(k, "")
                    for k in ("name", "body", "department", "role")
                },
            }
            text = managed_letter(entry["body"])
            preview = render_letter(
                text,
                Employee(
                    "0007",
                    "Avery Example",
                    "Design",
                    "Designer",
                    "2026-03-16",
                    "Jordan Example",
                ),
            )
        else:
            confirm = confirmation(
                "Save this template change? Earlier versions and snapshots used in batches are retained."
            )
            if confirm is not None:
                return confirm
            tid = library().save(
                owner(),
                g.hr_actor,
                tid,
                request.form.get("expected", -1, type=int),
                request.form.get("name", ""),
                request.form.get("department", ""),
                request.form.get("role", ""),
                request.form.get("body", ""),
                action=action,
                restore=request.form.get("restore", 0, type=int),
            )
            flash("Template version saved.")
            return redirect(url_for("hr.template_edit", tid=tid), 303)
    return render_template(
        "hr/template_edit.html",
        section="Template editor",
        tid=tid,
        entry=entry,
        hist=hist,
        preview=preview,
        fields=FIELDS,
        manage=g.hr_role in MANAGE,
    )


@hr.post("/batches/<uuid:key>/template")
def apply_template(key):
    require(*MANAGE)
    with store().locked(key, owner()) as job:
        entries = library().entries(owner())
        tid = request.form.get("choice")
        if tid == "assignments":
            rules = [snapshot(t) for t in entries if t["role"] or t["department"]]
            if not rules:
                raise BadRequest("No active department or role assignments.")
            changes = {"template_rules": rules}
        else:
            item = next((t for t in entries if str(t["id"]) == tid), None)
            if not item:
                raise NotFound()
            changes = {
                "template": item["body"],
                "template_ref": f"{item['name']} v{item['version']}",
                "template_rules": [],
            }
        store().update_inputs(key, owner(), request.form.get("revision", ""), changes)
        hr_store.audit(
            job,
            g.hr_actor,
            "template.applied",
            after=changes.get("template_ref", "Assignment snapshot"),
        )
    flash("Template selection frozen for this batch. Inspect the new preview.")
    return redirect(url_for("web.review", key=key), 303)


@hr.route("/audit", methods=["GET", "POST"])
def audit_log():
    require(*MANAGE)
    f = filters()
    args = request.form if request.method == "POST" else request.args
    actor = clean(args.get("actor", ""), 80, "actor")
    action = clean(args.get("action", ""), 80, "action")
    rows, count, page, pages = audit_page(
        store(),
        library(),
        owner(),
        f,
        actor,
        action,
        args.get("page", 1, type=int),
        g.hr_role == "admin",
    )
    return render_template(
        "hr/audit.html",
        section="Audit history",
        events=rows,
        count=count,
        f=f,
        actor=actor,
        action=action,
        page=page,
        pages=pages,
    )


@hr.route("/permissions", methods=["GET", "POST"])
def permissions():
    require("admin")
    if request.method == "POST":
        confirm = confirmation(
            "Change this workspace member's role? It takes effect on their next request."
        )
        if confirm is not None:
            return confirm
        change_role(
            request.form.get("username", ""),
            request.form.get("role", ""),
            request.form.get("expected", -1, type=int),
        )
        flash("Workspace permission updated.")
        return redirect(url_for("hr.permissions"), 303)
    return render_template(
        "hr/permissions.html", section="Workspace permissions", members=members()
    )
