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
    description = "The saved roster or letter has changed. Open the latest preview before continuing."


def review_revision(review: dict) -> str:
    return letter_revision(review.get("version", "") + review["template"])


def checked_review(job: Path, revision: str | None) -> dict:
    review = load_json(job / "review.json")
    if (revision is None and review.get("version")) or (revision is not None and revision != review_revision(review)):
        raise StaleLetter()
    return review


class Jobs:
    """Single-instance ephemeral job store; the generation claim also survives restarts."""

    def __init__(self, root: Path, ttl: int, capacity: int, history_days: int = 0):
        self.root, self.ttl, self.capacity = root, ttl, capacity
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.locks = [threading.RLock() for _ in range(32)]
        self.owner_locks = [threading.RLock() for _ in range(32)]
        self.processing: dict[UUID,dict] = {}
        self.progress_lock = threading.Lock()
        self.housekeeping = threading.Lock()
        self.next_sweep = 0.0
        self.next_prune = 0.0
        self.history = History(root, history_days) if history_days or (root / "analytics.sqlite3").is_file() else None

    def _lock(self, key: UUID):
        return self.locks[key.int % len(self.locks)]

    def owner_lock(self, owner: str):
        return self.owner_locks[hash(owner) % len(self.owner_locks)]

    def progress(self, key: UUID):
        with self.progress_lock:
            p=self.processing.get(key)
            return dict(p) if p is not None else None

    @contextmanager
    def locked(self, key: UUID, owner: str):
        with self._lock(key):
            yield self.owned(key, owner)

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

    def create(self, owner: str, filename: str, result: Validation, template: str, *,
               source: dict | None = None, key: UUID | None = None, actor: str = "batch processor") -> UUID:
        key = key or uuid4()
        path = self.root / f"job_{key.hex}"
        with self.housekeeping:
            if path.exists():
                self.owned(key, owner)
                return key
            if sum(1 for _ in self._directories()) >= self.capacity:
                raise ServiceUnavailable("Temporary workspace is full. Try again after older jobs expire.")
            path.mkdir(mode=0o700)
            try:
                save_json(path / "review.json", {
                    "filename": filename, "validation": result.serialize(), "template": template,
                    "source": source, "actor":actor,
                }, compact=True)
                save_json(path / "overview.json", compact_report(filename, result.report(), "review"), compact=True)
                from .hr_store import log, sidecar
                with sidecar(path,write=True) as db:
                    log(db,actor,"roster.uploaded",after=f"{len(result.rows)} nonblank rows")
                    log(db,actor,"roster.validated",after=f"{len(result.eligible)} eligible")
                    duplicate_count=sum(r.duplicate for r in result.rows)
                    if duplicate_count:
                        log(db,actor,"duplicate.detected",after=f"{duplicate_count} duplicate-ID rows")
                (path / "owner").write_text(owner, encoding="ascii")
            except (OSError,sqlite3.Error):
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
            if review.get("template_ref") or review.get("template_rules"):
                review.update(template_ref="",template_rules=[],version=uuid4().hex)
            temporary = job / "review.next"
            try:
                save_json(temporary, review, compact=True)
                temporary.replace(job / "review.json")
            finally:
                temporary.unlink(missing_ok=True)

    def update_inputs(self, key: UUID, owner: str, revision: str, changes: dict) -> None:
        with self._lock(key):
            job = self.owned(key, owner)
            if (job / "generation.claim").exists() or (job / "published").exists():
                raise Conflict("Generation already started. This batch can no longer be changed.")
            review = checked_review(job, revision)
            if "template" in changes and "template_rules" not in changes:
                review.update(template_ref="",template_rules=[])
            review.update(changes)
            review["version"] = uuid4().hex
            temp = job / "review.next"
            index = job / "overview.json"
            try:
                save_json(temp, review, compact=True)
                # Without an index the catalog reads the same authoritative review snapshot.
                index.unlink(missing_ok=True)
                temp.replace(job / "review.json")
                report = Validation.restore(review["validation"]).report()
                save_json(temp, compact_report(review["filename"], report, "review"), compact=True)
                temp.replace(index)
            finally:
                temp.unlink(missing_ok=True)

    def process(self, key: UUID, owner: str, revision: str | None = None, *, mail_mode: str = "",actor: str = "batch processor") -> bool:
        from .hr_records import generated_ids
        with self.owner_lock(owner), self._lock(key):
            path = self.owned(key, owner)
            if (path / "published" / "manifest.json").is_file():
                return False
            review = checked_review(path, revision)
            if review.get("blocked"):
                raise Conflict("A replacement roster needs attention. Return to Prepare before generating.")
            validation = Validation.restore(review["validation"])
            if not validation.eligible:
                raise Conflict("No valid employees to process. Correct the spreadsheet and upload again.")
            existing = generated_ids(self, owner, omit_job=key)
            if any(r.values["employee_id"].casefold() in existing for r in validation.eligible):
                raise Conflict("An employee ID already has a document in another active batch. "
                               "Open HR data quality to correct or exclude that row before processing.")
            try:
                with (path / "generation.claim").open("x", encoding="ascii") as claim:
                    claim.write(mail_mode)
            except FileExistsError:
                raise Conflict("Generation was already started. Refresh for results or start a new job if interrupted.") from None
            total=len(validation.eligible)
            def progress(written, failed):
                with self.progress_lock:
                    self.processing[key] = {"total":total,"written":written,"failed":failed}
            progress(0,0)
            try:
                generate(path, key.hex, review["filename"], validation, review["template"],review=review,progress=progress,actor=actor)
            finally:
                with self.progress_lock:
                    self.processing.pop(key,None)
            SERVER_LOG.info("Results published job=%s", key.hex)
            return True

    def discard(self, key: UUID, owner: str) -> bool:
        with self._lock(key):
            path = self.owned(key, owner)
            marker = self.root / (".revoked_" + key.hex)
            (path / "owner").rename(marker)
            return self._purge_revoked(path, marker)
