import re
import secrets
import shutil
import sqlite3
import stat
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4

from werkzeug.exceptions import Conflict, Gone, NotFound, ServiceUnavailable

from .catalog import Batch, compact_report
from .generation import SERVER_LOG, generate
from .history import History
from .letters import check_template, letter_revision
from .models import Validation
from .reports import load_json, save_json


class StaleLetter(Conflict):
    description = "The saved letter has changed since this preview. Review the latest letter before continuing."


def checked_review(job: Path, revision: str | None) -> dict:
    review = load_json(job / "review.json")
    if revision is not None and revision != letter_revision(review["template"]):
        raise StaleLetter()
    return review


class Jobs:
    """Single-instance ephemeral job store; the generation claim also survives restarts."""

    def __init__(self, root: Path, ttl: int, capacity: int, history_days: int = 0):
        self.root, self.ttl, self.capacity = root, ttl, capacity
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.locks = [threading.RLock() for _ in range(32)]
        self.housekeeping = threading.Lock()
        self.next_sweep = 0.0
        self.next_prune = 0.0
        self.history = History(root, history_days) if history_days or (root / "analytics.sqlite3").is_file() else None

    def _lock(self, key: UUID):
        return self.locks[key.int % len(self.locks)]

    def _directories(self):
        for path in self.root.iterdir():
            if not re.fullmatch(r"job_[a-f0-9]{32}", path.name):
                continue
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISDIR(info.st_mode) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                yield path

    def _purge_revoked(self, path: Path, marker: Path) -> bool:
        # Keep the revocation marker outside the tree: Windows may lock an active download.
        try:
            shutil.rmtree(path)
            marker.unlink()
        except OSError:
            SERVER_LOG.exception("Private file cleanup deferred job=%s", path.name[4:])
            return False
        return True

    def sweep(self, force: bool = False) -> int:
        removed = 0
        # Routine requests can defer cleanup; explicit sweeps still wait for a consistent store.
        if not self.housekeeping.acquire(blocking=force):
            return 0
        try:
            if not force and time.monotonic() < self.next_sweep:
                return 0
            for path in self._directories():
                lock = self._lock(UUID(path.name[4:]))
                if not lock.acquire(blocking=False):
                    continue
                try:
                    owner = path / "owner"
                    marker = self.root / (".revoked_" + path.name[4:])
                    if owner.is_file() and time.time() >= owner.stat().st_mtime + self.ttl:
                        try:
                            if self.history is not None and self.history.days:
                                self.history.archive(owner.read_text(encoding="ascii"),
                                                     Batch.read(UUID(path.name[4:]), path), time.time())
                        except (OSError, sqlite3.Error, ValueError, KeyError):
                            SERVER_LOG.exception("History incomplete at expiry job=%s", path.name[4:])
                            if self.history is not None:
                                self.history.gap.touch()
                        finally:
                            owner.rename(marker)
                    if marker.is_file():
                        removed += self._purge_revoked(path, marker)
                except OSError:
                    SERVER_LOG.exception("Expired job cleanup deferred job=%s", path.name[4:])
                finally:
                    lock.release()
            self.next_sweep = time.monotonic() + 60
            if self.history is not None and time.monotonic() >= self.next_prune:
                try:
                    self.history.prune(time.time())
                except sqlite3.Error:
                    SERVER_LOG.exception("Aggregate retention sweep deferred")
                self.next_prune = time.monotonic() + 60
        finally:
            self.housekeeping.release()
        return removed

    def create(self, owner: str, filename: str, result: Validation, template: str) -> UUID:
        key = uuid4()
        path = self.root / f"job_{key.hex}"
        with self.housekeeping:
            if sum(1 for _ in self._directories()) >= self.capacity:
                raise ServiceUnavailable("Temporary workspace is full. Try again after older jobs expire.")
            path.mkdir(mode=0o700)
            try:
                save_json(path / "review.json", {
                    "filename": filename, "validation": result.serialize(), "template": template,
                }, compact=True)
                save_json(path / "overview.json", compact_report(filename, result.report(), "review"), compact=True)
                (path / "owner").write_text(owner, encoding="ascii")
            except OSError:
                shutil.rmtree(path)
                raise
        SERVER_LOG.info("Validation stored job=%s", key.hex)
        return key

    def owned(self, key: UUID, owner: str) -> Path:
        path = self.root / f"job_{key.hex}"
        marker = path / "owner"
        try:
            if not secrets.compare_digest(marker.read_text(encoding="ascii"), owner):
                raise NotFound()
            if time.time() >= marker.stat().st_mtime + self.ttl:
                raise Gone("This job has expired. Upload the spreadsheet again.")
        except FileNotFoundError:
            raise NotFound() from None
        return path

    @contextmanager
    def reading(self, key: UUID, owner: str) -> Generator[Path, None, None]:
        path = self.owned(key, owner)
        try:
            yield path
        except FileNotFoundError:
            # Distinguish concurrent revocation from missing data in a still-owned job.
            self.owned(key, owner)
            raise

    def catalog(self, owner: str) -> list[Batch]:
        batches = []
        for path in self._directories():
            key = UUID(path.name[4:])
            try:
                with self.reading(key, owner) as job:
                    batches.append(Batch.read(key, job))
            except (Gone, NotFound):
                continue
        return batches

    @contextmanager
    def reporting(self, owner: str):
        # A natural expiry must not move a batch to history halfway through counting it.
        self.sweep(force=True)
        with self.housekeeping:
            yield self.catalog(owner), self.history if self.history and self.history.days else None

    def edit_template(self, key: UUID, owner: str, text: str, revision: str | None = None) -> None:
        with self._lock(key):
            job = self.owned(key, owner)
            if (job / "generation.claim").exists() or (job / "published").exists():
                raise Conflict("Generation already started. Create a new batch to change the letter.")
            review = checked_review(job, revision)
            review["template"] = check_template(text)
            temporary = job / "review.next"
            try:
                save_json(temporary, review, compact=True)
                temporary.replace(job / "review.json")
            finally:
                temporary.unlink(missing_ok=True)

    def process(self, key: UUID, owner: str, revision: str | None = None) -> None:
        with self._lock(key):
            path = self.owned(key, owner)
            if (path / "published" / "manifest.json").is_file():
                return
            review = checked_review(path, revision)
            validation = Validation.restore(review["validation"])
            if not validation.eligible:
                raise Conflict("No valid employees to process. Correct the spreadsheet and upload again.")
            try:
                (path / "generation.claim").touch(exist_ok=False)
            except FileExistsError:
                raise Conflict("Generation was already started. Refresh for results or start a new job if interrupted.") from None
            generate(path, key.hex, review["filename"], validation, review["template"])
            SERVER_LOG.info("Results published job=%s", key.hex)

    def discard(self, key: UUID, owner: str) -> bool:
        with self._lock(key):
            path = self.owned(key, owner)
            marker = self.root / (".revoked_" + key.hex)
            (path / "owner").rename(marker)
            return self._purge_revoked(path, marker)
