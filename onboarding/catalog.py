"""Small, employee-free projections for the private workspace views."""

from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from .models import Validation
from .reports import load_json


def compact_report(filename: str, report: dict, status: str) -> dict:
    return {"filename": filename, "status": status, "valid": report["valid_records"],
            "invalid": report["invalid_records"], "blank": report["blank_rows_skipped"],
            "documents": report.get("generated_documents", 0)}


@dataclass(frozen=True)
class Batch:
    key: UUID
    filename: str
    status: str
    valid: int
    invalid: int
    blank: int
    documents: int
    updated_ns: int
    created_ns: int

    @property
    def published(self) -> bool:
        return self.status in {"complete", "partial", "failed"}

    @property
    def label(self) -> str:
        return {"review": "Awaiting review", "started": "Generation started", "complete": "Complete",
                "partial": "Partial output", "failed": "Generation failed"}[self.status]

    @classmethod
    def read(cls, key: UUID, job: Path) -> "Batch":
        published = job / "published"
        folder = published if published.is_dir() else job
        index = folder / "overview.json"
        try:
            data = load_json(index)
        except FileNotFoundError:
            if folder == published:
                summary = load_json(folder / "manifest.json")["summary"]
                data = compact_report(summary["uploaded_filename"], summary, summary["status"])
            else:
                review = load_json(job / "review.json")
                data = compact_report(review["filename"], Validation.restore(review["validation"]).report(), "review")
        # Older jobs have no projection. Use the same event timestamps in either format.
        event = published / "manifest.json" if folder == published else job / "owner"
        claim = job / "generation.claim"
        if folder != published and claim.is_file():
            event = claim
            data["status"] = "started"
        return cls(key=key, updated_ns=event.stat().st_mtime_ns,
                   created_ns=(job / "owner").stat().st_mtime_ns, **data)


def select_batches(batches: list[Batch], state: str, query: str = "", order: str = "recent") -> list[Batch]:
    needle = query.casefold()
    filtered = [b for b in batches if (
        state == "all" or state == "review" and b.status == "review" or
        state == "published" and b.published or state == "corrections" and b.invalid > 0
    ) and (needle in b.filename.casefold() or needle in b.key.hex or needle in str(b.key)
           or needle in b.label.casefold())]
    if order == "name":
        return sorted(filtered, key=lambda b: (b.filename.casefold(), b.key.hex))
    return sorted(filtered, key=lambda b: (b.updated_ns, b.key.hex), reverse=order != "oldest")
