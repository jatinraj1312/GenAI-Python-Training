import logging
import re
import tempfile
import time
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .catalog import compact_report
from .letters import render_letter
from .models import Employee, Validation
from .reports import REPORTS, PrivateFormatter, save_json, write_summary

BUNDLE = "onboarding_documents.zip"
SERVER_LOG = logging.getLogger("onboarding.service")


def safe_part(text: str) -> str:
    text = re.sub(r"[^\w-]+", "_", unicodedata.normalize("NFC", text)).strip("_")
    return text.encode("utf-8")[:36].decode("utf-8", "ignore") or "record"


def write_document(output: Path, number: int, employee: Employee, letter: str) -> Path:
    identity = safe_part(employee.employee_id)
    folder = output / "employees" / f"r{number}_{identity}_{safe_part(employee.name)}"
    folder.mkdir()
    path = folder / f"onboarding_{identity}.txt"
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(letter)
    return path.relative_to(output)


def build_zip(output: Path, documents: list[dict]) -> None:
    with ZipFile(output / BUNDLE, "x", ZIP_DEFLATED) as bundle:
        for rel in [d["path"] for d in documents] + [f"reports/{name}" for name in REPORTS]:
            bundle.write(output / rel, rel)


def generate(job: Path, job_id: str, filename: str, validation: Validation, template: str) -> dict:
    """Publish a complete manifest atomically; private partial writes are never served."""
    started = time.monotonic()
    with tempfile.TemporaryDirectory(dir=job, prefix="stage_") as stage:
        output = Path(stage) / "output"
        reports = output / "reports"
        reports.mkdir(parents=True)
        (output / "employees").mkdir()
        logger = logging.Logger(f"job.{job_id}", logging.INFO)  # noqa: LOG001 - do not register one global logger per job.
        handler = logging.FileHandler(reports / "processing.log", encoding="utf-8")
        handler.setFormatter(PrivateFormatter(f"%(asctime)sZ %(levelname)s {job_id} %(message)s"))
        logger.addHandler(handler)
        docs: list[dict] = []
        failures: list[str] = []
        try:
            eligible = validation.eligible
            logger.info("Started; eligible rows=%d", len(eligible))
            for row in eligible:
                employee = row.employee()
                try:
                    rel = write_document(output, row.number, employee, render_letter(template, employee))
                except OSError:
                    failures.append(f"Row {row.number}: document could not be written.")
                    logger.error("Document write failed; row=%d", row.number)
                    SERVER_LOG.exception("Document write failed job=%s row=%d", job_id, row.number)
                    continue
                docs.append({"row": row.number, "path": rel.as_posix()})
            report = validation.report()
            save_json(reports / "validation_report.json", report)
            summary = {
                **report, "job_id": job_id, "processed_at": datetime.now(UTC).isoformat(),
                "uploaded_filename": filename, "processed_employees": len(docs),
                "generated_documents": len(docs), "failed_records": len(failures),
                "failed_operations": len(failures), "failures": failures,
                "document_seconds": round(time.monotonic() - started, 3),
                "status": "complete" if not failures else "partial" if docs else "failed",
            }
            logger.info("Finished document generation; written=%d failed=%d", len(docs), len(failures))
            write_summary(reports, summary)
            try:
                build_zip(output, docs)
                bundled = True
            except OSError:
                bundled = False
                failures.append("ZIP creation failed. Download the available files individually.")
                summary.update(status="partial" if docs else "failed", failed_operations=len(failures))
                logger.error("Archive could not be published")
                SERVER_LOG.exception("Archive creation failed job=%s", job_id)
                (output / BUNDLE).unlink(missing_ok=True)
                write_summary(reports, summary)
            manifest = {"summary": summary, "documents": docs, "bundle": bundled,
                        "processing_seconds": round(time.monotonic() - started, 3)}
            save_json(output / "manifest.json", manifest, compact=True)
            save_json(output / "overview.json", compact_report(filename, summary, summary["status"]), compact=True)
        finally:
            logger.removeHandler(handler)
            handler.close()
        output.rename(job / "published")
    return manifest
