"""Supplemental HR facts only. Originals remain in the existing job directory."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from werkzeug.exceptions import Conflict

SCHEMA = """
CREATE TABLE metadata(rownum INTEGER PRIMARY KEY, assignee TEXT NOT NULL DEFAULT '',
 decision TEXT NOT NULL DEFAULT 'pending', reason TEXT NOT NULL DEFAULT '', reviewer TEXT NOT NULL DEFAULT '',
 version INTEGER NOT NULL DEFAULT 0, seq INTEGER NOT NULL DEFAULT 0, updated TEXT NOT NULL, decided TEXT NOT NULL DEFAULT '');
CREATE TABLE versions(rownum INTEGER NOT NULL, version INTEGER NOT NULL, fields TEXT NOT NULL,
 recipient TEXT NOT NULL, body TEXT NOT NULL, template TEXT NOT NULL, reference TEXT NOT NULL,
 created TEXT NOT NULL, PRIMARY KEY(rownum,version));
CREATE TABLE events(id INTEGER PRIMARY KEY, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
 rownum INTEGER, before_value TEXT NOT NULL, after_value TEXT NOT NULL, result TEXT NOT NULL);
CREATE INDEX event_time ON events(at);
CREATE INDEX employee_events ON events(rownum,id);
CREATE TABLE resolutions(pair TEXT PRIMARY KEY, at TEXT NOT NULL, actor TEXT NOT NULL);
"""
LIBRARY = """
CREATE TABLE templates(id INTEGER PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, department TEXT NOT NULL,
 role TEXT NOT NULL, version INTEGER NOT NULL, archived INTEGER NOT NULL DEFAULT 0, touched REAL NOT NULL, expires REAL NOT NULL);
CREATE INDEX template_owner ON templates(owner);
CREATE TABLE revisions(template_id INTEGER REFERENCES templates(id) ON DELETE CASCADE, version INTEGER NOT NULL,
 name TEXT NOT NULL, department TEXT NOT NULL, role TEXT NOT NULL, body TEXT NOT NULL, at TEXT NOT NULL,
 actor TEXT NOT NULL, action TEXT NOT NULL, PRIMARY KEY(template_id,version));
"""


def now() -> str:
    return datetime.now(UTC).isoformat()


@contextmanager
def database(path: Path, schema: str, *, write: bool = False):
    app_id = {
        "hr.sqlite3": 0x46464831,
        "hr-templates.sqlite3": 0x46465431,
        "hr-permissions.sqlite3": 0x46465031,
    }[path.name]
    if path.is_symlink():
        raise RuntimeError("HR storage must be a private regular file.")
    if not write and not path.is_file():
        yield None
        return
    uri = path.resolve().as_uri() + ("?mode=rwc" if write else "?mode=ro")
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=5)
    except sqlite3.OperationalError:
        if not path.parent.is_dir():
            raise FileNotFoundError(
                "The private batch directory is unavailable."
            ) from None
        raise
    with closing(connection) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        ver = db.execute("PRAGMA user_version").fetchone()[0]
        identity = db.execute("PRAGMA application_id").fetchone()[0]
        if ver == 0:
            if (
                identity
                or db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table'"
                ).fetchone()
            ):
                raise RuntimeError("Unknown HR database; no changes made.")
            if not write:
                yield None  # The first writer has not committed schema creation yet.
                return
            for statement in schema.split(";"):
                if statement.strip():
                    db.execute(statement)
            db.execute("PRAGMA user_version=1")
            db.execute(f"PRAGMA application_id={app_id}")
        elif ver != 1 or identity != app_id:
            raise RuntimeError("Unsupported or unrelated HR database; no changes made.")
        yield db
        if write:
            db.commit()


def sidecar(job: Path, *, write: bool = False):
    return database(job / "hr.sqlite3", SCHEMA, write=write)


def log(db, actor, action, row=None, before="", after="", result="ok"):
    db.execute(
        "INSERT INTO events(at,actor,action,rownum,before_value,after_value,result) VALUES(?,?,?,?,?,?,?)",
        (now(), actor, action, row, str(before), str(after), result),
    )


def audit(job, actor, action, row=None, before="", after="", result="ok"):
    with sidecar(job, write=True) as db:
        log(db, actor, action, row, before, after, result)


def metadata(db, row):
    meta = (
        db.execute("SELECT * FROM metadata WHERE rownum=?", (row,)).fetchone()
        if db
        else None
    )
    return (
        dict(meta)
        if meta
        else {
            "rownum": row,
            "assignee": "",
            "decision": "pending",
            "reason": "",
            "reviewer": "",
            "version": 0,
            "seq": 0,
            "updated": "",
            "decided": "",
        }
    )


def transition(db, number, expected, **changes):
    m = metadata(db, number)
    if m["seq"] != expected:
        raise Conflict("This employee record changed. Reload before continuing.")
    m.update(changes, updated=now(), seq=expected + 1)
    db.execute(
        """INSERT OR REPLACE INTO metadata VALUES(:rownum,:assignee,:decision,:reason,:reviewer,
                  :version,:seq,:updated,:decided)""",
        m,
    )
    return m


def append_version(db, number, version, values, recipient, body, template, reference):
    db.execute(
        "INSERT INTO versions VALUES(?,?,?,?,?,?,?,?)",
        (
            number,
            version,
            json.dumps(values, ensure_ascii=False),
            recipient,
            body,
            template,
            reference,
            now(),
        ),
    )
