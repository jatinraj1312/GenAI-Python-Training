"""Read-through views of live roster rows; no second employee directory."""

import hashlib
import json
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import UUID

from flask import current_app, has_app_context
from werkzeug.exceptions import BadRequest, Conflict, Gone, NotFound

from . import hr_store
from .delivery import DB as MAIL_DB
from .delivery import connect as mail_connect
from .generation import SERVER_LOG, document_path
from .letters import render_letter, selected_letter
from .models import FIELDS, Employee, Row, Validation
from .reports import load_json
from .validation import validate


@dataclass
class Record:
    key: UUID
    row: Row
    version: int
    meta: dict
    revision: str
    state: str
    updated: str
    reference: str
    mail: str = "not queued"
    issues: list = field(default_factory=list)

    @property
    def handle(self):
        return f"{self.key.hex}:{self.row.number}:{self.version}"

    @property
    def token(self):
        phase = "Ready" if self.state == "Duplicate hold" else self.state
        return f"{self.revision}:{self.row.number}:{self.meta['seq']}:{self.version}:{phase}"

    @property
    def steps(self):
        return (
            int(not self.row.errors and self.state not in {"Blocked", "Duplicate hold"})
            + int(bool(self.version))
            + int(self.state == "Completed")
        )

    def tasks(self, today: date):
        actions = []
        if self.state != "Completed":
            actions.append(
                {
                    "Invalid": "Correct validation errors",
                    "Ready": "Generate letter",
                    "Processing": "Generation in progress",
                    "Failed": "Retry generation",
                    "Pending review": "Review document",
                    "Rejected": "Correct rejected letter",
                    "Blocked": "Resolve replacement roster",
                    "Duplicate hold": "Resolve the existing employee ID",
                }[self.state]
            )
            joining = self.row.values["joining_date"]
            if "joining_date" not in self.row.errors and joining:
                day = date.fromisoformat(joining)
                if day < today:
                    actions.append("Joining date has passed")
                elif day <= today + timedelta(days=7):
                    actions.append("Joining within 7 days")
        if self.mail in {"failed", "uncertain"}:
            actions.append("Check email attempt")
        return actions


def iso_ns(ns):
    return datetime.fromtimestamp(ns / 1e9, UTC).isoformat()


def records_in(job, key, *, assignee=None, running=False, include_mail=True):
    from .jobs import review_revision

    review = load_json(job / "review.json")
    val = Validation.restore(review["validation"])
    review["_original_rows"] = {row.number: row for row in val.rows}
    path = job / "published" / "manifest.json"
    manifest = load_json(path) if path.is_file() else {}
    docs = {d["row"]: d for d in manifest.get("documents", [])}
    if manifest:
        manifest["_document_rows"] = docs
    claimed = (job / "generation.claim").is_file()
    stamp = iso_ns((path if manifest else job / "review.json").stat().st_mtime_ns)
    with hr_store.sidecar(job) as db:
        metas = (
            {r["rownum"]: dict(r) for r in db.execute("SELECT * FROM metadata")}
            if db
            else {}
        )
        latest = (
            {
                r["rownum"]: r
                for r in db.execute("""SELECT v.rownum,v.fields,v.recipient,v.reference FROM versions v
             JOIN metadata m ON m.rownum=v.rownum AND m.version=v.version""")
            }
            if db
            else {}
        )
    mail = {}
    mail_default = "not queued"
    if include_mail and (job / MAIL_DB).is_file():
        try:
            if has_app_context():
                mail = current_app.extensions["delivery"].row_activity(job, key)
            else:
                with closing(mail_connect(job)) as db:
                    mail = {
                        r["rownum"]: (r["status"] if r["status"] != "sending" else "uncertain","")
                        for r in db.execute("SELECT rownum,status FROM items")
                    }
        except sqlite3.Error:
            SERVER_LOG.exception("HR email history unavailable job=%s", key.hex)
            mail_default = "unavailable"
    elif include_mail and (job / "email.started").exists():
        mail_default = "unavailable"
    out = []
    revision = review_revision(review)
    for row in val.rows:
        number = row.number
        meta = metas.get(number) or hr_store.metadata(None, number)
        if assignee is not None and meta["assignee"] != assignee:
            continue
        version = meta["version"] or int(number in docs)
        if meta["version"] and number not in latest:
            raise Conflict(
                "Current document metadata is incomplete. Contact the workspace operator."
            )
        reference = docs.get(number, {}).get("template_ref", "Batch letter")
        if number in latest:
            v = latest[number]
            row = Row(number, json.loads(v["fields"]), recipient=v["recipient"])
            reference = v["reference"]
        if row.errors:
            state = "Invalid"
        elif version:
            state = {
                "approved": "Completed",
                "pending": "Pending review",
                "rejected": "Rejected",
            }[meta["decision"]]
        elif running:
            state = "Processing"
        elif claimed:
            state = "Failed"
        else:
            state = "Blocked" if review.get("blocked") else "Ready"
        email_state,email_time=mail.get(number,(mail_default,""))
        out.append(
            Record(
                key,
                row,
                version,
                meta,
                revision,
                state,
                max(meta["updated"],stamp,email_time),
                reference,
                email_state,
            )
        )
    return out, review, manifest


def workspace_records(store, owner, assignee=None):
    out = []
    resolved = set()
    for batch in store.catalog(owner):
        try:
            with store.reading(batch.key, owner) as job:
                records, _, _ = records_in(
                    job,
                    batch.key,
                    assignee=assignee,
                    running=store.progress(batch.key) is not None,
                )
                out.extend(records)
                with hr_store.sidecar(job) as db:
                    if db:
                        resolved.update(
                            r[0] for r in db.execute("SELECT pair FROM resolutions")
                        )
        except (Gone, NotFound):
            continue
    mark_issues(out, resolved)
    return out


def mark_issues(records, resolved):
    groups = defaultdict(list)
    for r in records:
        v = r.row.values
        r.issues.extend(
            {"field": k, "level": "error", "message": s}
            for k, s in r.row.errors.items()
        )
        r.issues.extend(
            {"field": k, "level": "warning", "message": s}
            for k, s in r.row.type_warnings.items()
        )
        if r.row.email_error:
            r.issues.append(
                {
                    "field": "email",
                    "level": "warning",
                    "message": r.row.email_error
                    + " Correct the mailbox before sending.",
                }
            )
        elif not r.row.recipient:
            r.issues.append(
                {
                    "field": "email",
                    "level": "warning",
                    "message": "No email address; document generation is still available.",
                }
            )
        for kind, value in (
            ("Employee ID", v["employee_id"]),
            ("Email", r.row.recipient),
        ):
            if value:
                groups[kind, value.casefold()].append(r)
        plain = unicodedata.normalize("NFKD", v["name"].casefold())
        words = re.findall(
            r"[^\W_]+", "".join(c for c in plain if not unicodedata.combining(c))
        )
        if len(words) >= 2 and v["department"] and v["joining_date"]:
            groups[
                "Similar name",
                (words[0][0], words[-1], v["department"].casefold(), v["joining_date"]),
            ].append(r)
        if all(v.values()):
            groups[
                "Matching details",
                tuple(v[k].casefold() for k in FIELDS if k != "employee_id"),
            ].append(r)
    for (kind, value), group in groups.items():
        if len(group) < 2:
            continue
        # A letter edit or unrelated roster correction must not reopen an unchanged identity decision.
        membership = sorted(
            (r.key.hex, r.row.number, r.row.values["employee_id"], r.row.values["name"])
            for r in group
        )
        signature = hashlib.sha256(
            json.dumps((kind, value, membership), ensure_ascii=False).encode()
        ).hexdigest()
        published = sum(bool(r.version) for r in group)
        for r in group:
            token = hashlib.sha256(
                f"{kind}:{signature}:{r.key}:{r.row.number}".encode()
            ).hexdigest()
            hard = kind == "Employee ID" and (
                r.row.duplicate or (published and not r.version)
            )
            if token in resolved and not hard:
                continue
            if hard and r.state == "Ready":
                r.state = "Duplicate hold"
            others = [p for p in group[:5] if p is not r][:4]
            r.issues.append(
                {
                    "field": {"Employee ID": "employee_id", "Email": "email"}.get(
                        kind, "name"
                    ),
                    "level": "error" if hard else "warning",
                    "kind": kind,
                    "signature": token,
                    "hard": hard,
                    "peers": others,
                    "count": len(group) - 1,
                    "message": f"{kind} matches {len(group) - 1} other row(s). "
                    + (
                        "Correct the ID or exclude this row."
                        if hard
                        else "Inspect the records; no automatic merge."
                    ),
                }
            )


def generated_ids(store, owner, *, omit_job=None, omit_row=None):
    found = set()
    for b in store.catalog(owner):
        if b.key == omit_job and omit_row is None:
            continue
        try:
            with store.reading(b.key, owner) as job:
                if not b.published and not (job / "generation.claim").is_file():
                    continue
                rows, _, _ = records_in(job, b.key, include_mail=False)
                found.update(
                    r.row.values["employee_id"].casefold()
                    for r in rows
                    if r.version and (b.key, r.row.number) != (omit_job, omit_row)
                )
        except (Gone, NotFound):
            continue
    return found


def locate(job, key, number, assignee=None):
    records, review, manifest = records_in(job, key, assignee=assignee)
    record = next((r for r in records if r.row.number == number), None)
    if record is None:
        raise NotFound()
    return record, review, manifest


def artifact(job: Path, record, review, manifest, version: int):
    """Return a checked, row-specific snapshot, never a path supplied by a client."""
    if version < 1 or version > record.version:
        raise NotFound()
    n = record.row.number
    doc = manifest.get("_document_rows", {}).get(n)
    if version == 1 and doc is not None:
        return original_artifact(
            job, review["_original_rows"][n], review, manifest, doc
        )
    with hr_store.sidecar(job) as db:
        stored = (
            db.execute(
                "SELECT * FROM versions WHERE rownum=? AND version=?", (n, version)
            ).fetchone()
            if db
            else None
        )
    if stored:
        fields = json.loads(stored["fields"])
        if render_letter(stored["template"], Employee(**fields)) != stored["body"]:
            raise Conflict("The saved revision failed its employee-content check.")
        return {**dict(stored), "fields": fields}
    raise NotFound()


def original_artifact(job, original, review, manifest, doc, *, missing_not_found=False):
    n = original.number
    if original.errors or original.duplicate or doc["row"] != n:
        raise Conflict("Document and validated row do not match.")
    employee = original.employee()
    letter, ref = selected_letter(review, employee)
    rel = document_path(n, employee)
    path = job / "published" / rel
    if missing_not_found and rel.as_posix() == doc["path"] and not path.is_file():
        raise NotFound()
    if rel.as_posix() != doc["path"] or path.resolve() != path or not path.is_file():
        raise Conflict(
            "The original employee document is missing or incorrectly associated."
        )
    body = render_letter(letter, employee)
    expected = body.encode("utf-8")
    if path.stat().st_size != len(expected) or path.read_bytes() != expected:
        raise Conflict("Document integrity check failed; no document was served.")
    return {
        "rownum": n,
        "version": 1,
        "fields": original.values,
        "recipient": original.recipient,
        "body": body,
        "template": letter,
        "reference": doc.get("template_ref", ref),
        "created": manifest["summary"]["processed_at"],
    }


def rechecked(number, form):
    cells = tuple(form.get(k, "") for k in (*FIELDS, "email"))
    result = validate([(1, (*FIELDS, "email")), (number, cells)], [])
    if not result.rows:
        raise BadRequest("At least one employee field is required.")
    return result.rows[0]


def replace_row(result, row):
    result.rows = [row if r.number == row.number else r for r in result.rows]
    ids = Counter(
        r.values["employee_id"].casefold()
        for r in result.rows
        if r.values["employee_id"] and not r.id_error and "excluded" not in r.errors
    )
    for r in result.rows:
        if r.id_error:
            continue
        r.duplicate = bool(
            "excluded" not in r.errors
            and r.values["employee_id"]
            and ids[r.values["employee_id"].casefold()] > 1
        )
        if r.duplicate:
            r.errors["employee_id"] = "Duplicate ID; make every ID unique."
        else:
            r.errors.pop("employee_id", None)
    return result
