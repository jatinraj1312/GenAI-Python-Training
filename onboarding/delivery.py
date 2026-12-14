import sqlite3
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from uuid import UUID, uuid4

from flask import Flask
from werkzeug.exceptions import Conflict, Gone, NotFound

from .generation import SERVER_LOG
from .jobs import Jobs
from .letters import selected_letter
from .mailer import MailFailure, MailSettings, build_message, submit_message
from .models import Row, Validation
from .reports import load_json

DB = "delivery.sqlite3"
STATE_SQL = """CASE WHEN status='sending' AND (worker!=? OR ?=0) THEN 'uncertain' ELSE status END"""
SCHEMA = """
CREATE TABLE IF NOT EXISTS items(
 rownum INTEGER PRIMARY KEY, recipient TEXT NOT NULL, status TEXT NOT NULL,
 reason TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, worker TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS attempts(
 rownum INTEGER NOT NULL, seq INTEGER NOT NULL, started TEXT NOT NULL, finished TEXT,
 status TEXT NOT NULL, reason TEXT NOT NULL, message_id TEXT NOT NULL, PRIMARY KEY(rownum,seq));
"""


class QueueUnavailable(RuntimeError):
    """The outbox is durable but the dispatcher could not be started."""


def recipients(rows: list[Row], cfg: MailSettings) -> dict[int, str]:
    addresses = Counter(r.recipient.casefold() for r in rows if r.recipient)
    reasons = {}
    for r in rows:
        if r.errors or r.duplicate:
            continue
        reason = r.email_error
        if not reason and not r.recipient:
            reason = "Missing email address."
        elif not reason and addresses[r.recipient.casefold()] > 1:
            reason = "Shared recipient address; verify the roster."
        elif not reason and not cfg.allows(r.recipient):
            reason = "Recipient outside the configured domain policy."
        reasons[r.number] = reason
    return reasons


def approval(job: Path) -> str:
    claim = job / "generation.claim"
    return claim.read_text(encoding="ascii") if claim.is_file() else ""


def connect(job: Path):
    db = sqlite3.connect((job / DB).as_uri() + "?mode=rw", uri=True, timeout=3)
    db.row_factory = sqlite3.Row
    return db


class Delivery:
    """Single-process dispatcher; only explicit, verified POST actions schedule work."""

    def __init__(self, app: Flask, store: Jobs):
        self.app, self.store = app, store
        self.config = MailSettings.load(app.config)
        self.instance = uuid4().hex
        self.pool = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="firstfolio-mail"
        )
        self.guard = threading.Lock()
        self.scheduled: set[UUID] = set()

    def require(self, job: Path):
        if (
            not self.config.enabled
            or self.config.problem
            or approval(job) != self.config.mode
        ):
            raise Conflict(
                "This batch has no matching email approval, or the email policy changed."
            )

    def row_activity(self, job: Path, key: UUID):
        with self.guard:
            active=key in self.scheduled
        with closing(connect(job)) as db:
            return {r["rownum"]:(r["state"],r["at"] or "") for r in db.execute(
                f"""SELECT i.rownum,i.state,COALESCE(a.finished,a.started) AS at
                FROM (SELECT rownum,attempts,{STATE_SQL} AS state FROM items) i
                LEFT JOIN attempts a ON a.rownum=i.rownum AND a.seq=i.attempts""",(self.instance,active))}

    def queue(
        self,
        key: UUID,
        owner: str,
        *,
        row: int | None = None,
        action: str = "",
        expected: int = -1,
    ):
        with self.store.locked(key, owner) as job:
            self.require(job)
            manifest = load_json(job / "published" / "manifest.json")
            if not (job / DB).exists():
                if (job / "email.started").exists():
                    raise Conflict(
                        "Delivery history is missing. Do not replay this batch; reconcile with provider logs."
                    )
                temp = job / "delivery.next"
                try:
                    temp.unlink(missing_ok=True)
                    with closing(sqlite3.connect(temp)) as initial, initial:
                        initial.executescript(SCHEMA)
                        validation = Validation.restore(
                            load_json(job / "review.json")["validation"]
                        )
                        reasons = recipients(validation.rows, self.config)
                        written = {d["row"] for d in manifest["documents"]}
                        for r in validation.eligible:
                            reason = (
                                reasons[r.number]
                                if r.number in written
                                else "Document was not generated."
                            )
                            initial.execute(
                                "INSERT INTO items(rownum,recipient,status,reason) VALUES(?,?,?,?)",
                                (
                                    r.number,
                                    r.recipient,
                                    "skipped" if reason else "queued",
                                    reason,
                                ),
                            )
                    temp.replace(job / DB)
                finally:
                    temp.unlink(missing_ok=True)
            if row is not None:
                with closing(connect(job)) as db, db:
                    item = db.execute(
                        "SELECT status,attempts FROM items WHERE rownum=?", (row,)
                    ).fetchone()
                    if not item:
                        raise NotFound()
                    allowed = {
                        "retry": {"failed"},
                        "resend": {"accepted", "simulated", "uncertain", "sending"},
                    }
                    if (
                        item["status"] not in allowed.get(action, set())
                        or item["attempts"] != expected
                    ):
                        raise Conflict(
                            "That email attempt changed. Refresh the results before continuing."
                        )
                    if item["status"] == "sending":
                        db.execute(
                            "UPDATE attempts SET status='uncertain',reason=? WHERE rownum=? AND seq=?",
                            ("Previous attempt was interrupted.", row, expected),
                        )
                    db.execute(
                        "UPDATE items SET status='queued',reason='' WHERE rownum=?",
                        (row,),
                    )
                    SERVER_LOG.info(
                        "Email %s requested job=%s row=%d", action, key.hex, row
                    )
            (job / "email.started").touch(exist_ok=True)
            with self.guard:
                if key not in self.scheduled:
                    self.scheduled.add(key)
                    try:
                        future = self.pool.submit(self._drain, key, owner)
                    except RuntimeError as exc:
                        self.scheduled.discard(key)
                        raise QueueUnavailable("Email dispatcher unavailable.") from exc
                else:
                    return
            future.add_done_callback(partial(self._worker_done, key))

    def _worker_done(self, key: UUID, future):
        error = future.exception()
        if error is not None:
            SERVER_LOG.error(
                "Email queue interrupted job=%s; operator review required",
                key.hex,
                exc_info=(type(error), error, error.__traceback__),
            )
            with self.guard:
                self.scheduled.discard(key)

    def _drain(self, key: UUID, owner: str):
        try:
            with self.store.locked(key, owner) as job:
                review = load_json(job / "review.json")
                rows = {
                    r.number: r
                    for r in Validation.restore(review["validation"]).eligible
                }
                manifest = load_json(job / "published" / "manifest.json")
                paths = {d["row"]: d["path"] for d in manifest["documents"]}
            while True:
                with self.store.locked(key, owner) as job, closing(connect(job)) as db:
                    self.require(job)
                    item = db.execute(
                        "SELECT * FROM items WHERE status='queued' ORDER BY rownum LIMIT 1"
                    ).fetchone()
                    if not item:
                        with self.guard:
                            self.scheduled.discard(key)
                        return
                    number, seq = item["rownum"], item["attempts"] + 1
                    message_id = f"<{key.hex}.{number}.{seq}@{self.config.sender.rsplit('@', 1)[1]}>"
                    with db:
                        db.execute(
                            "UPDATE items SET status='sending',attempts=?,worker=? WHERE rownum=?",
                            (seq, self.instance, number),
                        )
                        db.execute(
                            "INSERT INTO attempts VALUES(?,?,?,NULL,'sending','',?)",
                            (number, seq, datetime.now(UTC).isoformat(), message_id),
                        )
                    status, reason = "failed", ""
                    try:
                        r = rows.get(number)
                        if (
                            r is None
                            or number not in paths
                            or r.recipient != item["recipient"]
                        ):
                            raise MailFailure(
                                "Recipient and generated row could not be matched."
                            )
                        message = build_message(
                            self.config,
                            self.app.jinja_env,
                            job,
                            message_id,
                            r,
                            selected_letter(review, r.employee())[0],
                            paths[number],
                        )
                        if self.config.dry:
                            message.as_bytes()
                            status = "simulated"
                        else:
                            submit_message(self.config, message, r.recipient)
                            status = "accepted"
                    except MailFailure as exc:
                        status, reason = (
                            ("uncertain" if exc.uncertain else "failed"),
                            str(exc),
                        )
                    except OSError:
                        reason = "The generated attachment could not be read."
                    with db:
                        db.execute(
                            "UPDATE items SET status=?,reason=? WHERE rownum=?",
                            (status, reason, number),
                        )
                        db.execute(
                            "UPDATE attempts SET status=?,reason=?,finished=? WHERE rownum=? AND seq=?",
                            (
                                status,
                                reason,
                                datetime.now(UTC).isoformat(),
                                number,
                                seq,
                            ),
                        )
                    log = (
                        SERVER_LOG.warning
                        if status in {"failed", "uncertain"}
                        else SERVER_LOG.info
                    )
                    log(
                        "Email attempt job=%s row=%d attempt=%d outcome=%s",
                        key.hex,
                        number,
                        seq,
                        status,
                    )
        except (Gone, NotFound):
            SERVER_LOG.info("Email queue expired or removed job=%s", key.hex)
        with self.guard:
            self.scheduled.discard(key)

    def status(
        self, job: Path, key: UUID, page: int = 1, *, summary_only: bool = False
    ) -> dict:
        mode = approval(job)
        if not mode or not (job / "published").is_dir():
            return {}
        with self.guard:
            active = key in self.scheduled
        result = {
            "mode": mode,
            "active": active,
            "counts": {},
            "items": [],
            "history": {},
            "pages": 1,
            "page": 1,
            "can_send": self.config.enabled
            and not self.config.problem
            and self.config.mode == mode,
        }
        if not (job / DB).is_file():
            if (job / "email.started").is_file():
                result["unavailable"] = True
            else:
                result["pending"] = True
            return result
        with closing(connect(job)) as db:
            db.execute("BEGIN")
            # A sending claim from an interrupted worker is never a safe retry.
            view = STATE_SQL
            groups = db.execute(
                f"SELECT {view} AS state,COUNT(*) n FROM items GROUP BY state",
                (self.instance, active),
            ).fetchall()
            counts = {r["state"]: r["n"] for r in groups}
            result["counts"] = counts
            if summary_only:
                return result
            pages = max(1, (sum(counts.values()) + 49) // 50)
            page = min(pages, max(1, page))
            items = [
                dict(r)
                for r in db.execute(
                    f"SELECT rownum,recipient,{view} AS state,reason,attempts "
                    "FROM items ORDER BY rownum LIMIT 50 OFFSET ?",
                    (self.instance, active, (page - 1) * 50),
                )
            ]
            history: dict[int, list] = {}
            if items:
                for event in db.execute(
                    "SELECT * FROM attempts WHERE rownum BETWEEN ? AND ? ORDER BY rownum,seq DESC",
                    (items[0]["rownum"], items[-1]["rownum"]),
                ):
                    history.setdefault(event["rownum"], []).append(dict(event))
            result.update(items=items, history=history, page=page, pages=pages)
        return result
