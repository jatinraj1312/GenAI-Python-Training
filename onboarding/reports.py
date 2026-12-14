import json
import logging
import time
import traceback
from pathlib import Path

REPORTS = ("processing_summary.txt", "processing_summary.json", "validation_report.json", "processing.log")


def save_json(path: Path, data: dict, *, compact: bool = False) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=None if compact else 2,
                      separators=(",", ":") if compact else None)
    path.write_text(text, encoding="utf-8")


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_summary(folder: Path, summary: dict) -> None:
    save_json(folder / REPORTS[1], summary)
    lines = ["EMPLOYEE ONBOARDING | PROCESSING SUMMARY", ""]
    for key, value in summary.items():
        if key not in {"warnings", "errors", "failures"}:
            lines.append(f"{key.replace('_', ' ').capitalize()}: {value}")
    lines += ["", "Warnings and corrections"]
    lines.extend(summary["warnings"])
    for error in summary["errors"]:
        for field, message in error["fields"].items():
            lines.append(f"Row {error['row']} | {field}: {message}")
    lines.extend(summary["failures"])
    if not any(summary[k] for k in ("warnings", "errors", "failures")):
        lines.append("None.")
    (folder / REPORTS[0]).write_text("\n".join(lines) + "\n", encoding="utf-8")


class PrivateFormatter(logging.Formatter):
    """Keep the traceback locations, but not exception text (it may contain input or paths)."""

    converter = time.gmtime

    def formatException(self, ei) -> str:
        kind, _, tb = ei
        frames = traceback.extract_tb(tb)
        return "\n".join(["Traceback (locations only):", *(
            f"  {Path(f.filename).name}:{f.lineno} in {f.name}" for f in frames
        ), kind.__name__])
