"""Count-only reporting facts. No names, filenames, letter text or download identifiers."""

import hashlib
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .catalog import Batch


@dataclass
class Counts:
    batches: int = 0
    eligible: int = 0
    invalid: int = 0
    blank: int = 0
    letters: int = 0
    published: int = 0
    issues: int = 0

    @property
    def records(self) -> int:
        return self.eligible + self.invalid

    def add(self, other: "Counts") -> None:
        self.batches += other.batches
        self.eligible += other.eligible
        self.invalid += other.invalid
        self.blank += other.blank
        self.letters += other.letters
        self.published += other.published
        self.issues += other.issues


def events(batch: Batch):
    yield batch.created_ns / 1e9, Counts(batches=1, eligible=batch.valid, invalid=batch.invalid, blank=batch.blank)
    if batch.published:
        yield batch.updated_ns / 1e9, Counts(letters=batch.documents, published=1,
                                             issues=int(batch.status in {"partial", "failed"}))


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


class History:
    """Archive each expired batch at most once; live jobs remain the source of truth."""

    def __init__(self, root: Path, days: int):
        self.path = root / "analytics.sqlite3"
        self.gap = root / ".analytics-gap"
        self.days = days
        with closing(self.connect()) as db, db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in {0, 1, 2}:
                raise RuntimeError("Unsupported analytics schema version; no migration was applied.")
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if (version == 0 and tables) or (version > 0 and not {"events", "tracking"} <= tables):
                raise RuntimeError("Unrecognized database at the analytics path; no migration was applied.")
            if version == 0:
                db.executescript("""
                    BEGIN;
                    CREATE TABLE IF NOT EXISTS tracking (id INTEGER PRIMARY KEY CHECK(id=1), since REAL NOT NULL);
                    CREATE TABLE IF NOT EXISTS events (
                        owner TEXT NOT NULL, fingerprint TEXT NOT NULL, phase INTEGER NOT NULL,
                        ts REAL NOT NULL, format TEXT NOT NULL, batches INTEGER NOT NULL,
                        eligible INTEGER NOT NULL, invalid INTEGER NOT NULL, blank INTEGER NOT NULL,
                        letters INTEGER NOT NULL, published INTEGER NOT NULL, issues INTEGER NOT NULL,
                        PRIMARY KEY(owner, fingerprint, phase));
                    CREATE INDEX IF NOT EXISTS owner_time ON events(owner, ts);
                    CREATE INDEX IF NOT EXISTS retention ON events(ts);
                    PRAGMA user_version=1;
                """)
                db.execute("INSERT OR IGNORE INTO tracking VALUES (1, ?)", (time.time(),))
            if version < 2:
                db.execute("CREATE TABLE IF NOT EXISTS policy (id INTEGER PRIMARY KEY CHECK(id=1), "
                           "days INTEGER NOT NULL, enabled INTEGER NOT NULL)")
                db.execute("INSERT OR IGNORE INTO policy VALUES (1, ?, 1)", (days or 30,))
                db.execute("PRAGMA user_version=2")
            old_days, was_enabled = db.execute("SELECT days, enabled FROM policy WHERE id=1").fetchone()
            self.prune_days = days or old_days
            now = time.time()
            boundary = now if days and not was_enabled else now - min(old_days, self.prune_days) * 86400
            db.execute("UPDATE tracking SET since=MAX(since,?) WHERE id=1", (boundary,))
            db.execute("UPDATE policy SET days=?, enabled=? WHERE id=1", (self.prune_days, bool(days)))
            self.started = db.execute("SELECT since FROM tracking WHERE id=1").fetchone()[0]

    def connect(self):
        return sqlite3.connect(self.path, timeout=3)

    def coverage(self, now: float) -> float:
        gap = self.gap.stat().st_mtime if self.gap.is_file() else 0
        return max(self.started, gap, now - self.days * 86400)

    def archive(self, owner: str, batch: Batch, now: float) -> None:
        rows = [(digest(owner), digest(batch.key.hex), phase, stamp, Path(batch.filename).suffix[1:].lower(),
                 count.batches, count.eligible, count.invalid, count.blank, count.letters, count.published,
                 count.issues) for phase, (stamp, count) in enumerate(events(batch))
                if stamp >= now - self.days * 86400]
        if rows:
            with closing(self.connect()) as db, db:
                db.executemany("INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)

    def prune(self, now: float) -> None:
        cutoff = now - self.prune_days * 86400
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM events WHERE ts < ?", (cutoff,))
            db.execute("UPDATE tracking SET since=MAX(since, ?) WHERE id=1 AND since < ?", (cutoff, cutoff))
        self.started = max(self.started, cutoff)

    def grouped(self, owner: str, start: float, end: float, fmt: str, unit: int, now: float):
        sql = """SELECT CAST(ts / ? AS INTEGER) * ? AS bucket, SUM(batches), SUM(eligible), SUM(invalid),
                        SUM(blank), SUM(letters), SUM(published), SUM(issues)
                 FROM events WHERE owner=? AND ts>=? AND ts<?"""
        args: list[object] = [unit, unit, digest(owner), max(start, now - self.days * 86400), end]
        if fmt != "all":
            sql += " AND format=?"
            args.append(fmt)
        with closing(self.connect()) as db:
            return [(row[0], Counts(*row[1:])) for row in db.execute(sql + " GROUP BY bucket", args)]
