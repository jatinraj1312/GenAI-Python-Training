import re
import unicodedata
from collections import defaultdict
from datetime import date, datetime

from .models import FIELDS, InputError, Row, Validation
from .reader import Formula

FIELD_LIMIT = 160


def normalize_header(value: object) -> str:
    return re.sub(r"[\s_]+", "_", str(value or "").strip().casefold())


def joining_date(value: object) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return date.fromisoformat(text).isoformat()
    match = re.fullmatch(r"(\d{1,2})([/-])(\d{1,2})\2(\d{4})", text)
    if not match:
        raise ValueError("Unsupported date format")
    return date(int(match[4]), int(match[3]), int(match[1])).isoformat()


def validate(raw: list[tuple[int, tuple]], warnings: list[str]) -> Validation:
    headers = [normalize_header(v) for v in raw[0][1]]
    missing = [key for key in FIELDS if key not in headers]
    if missing:
        raise InputError("Missing required columns: " + ", ".join(missing) + ".")
    if any(headers.count(key) != 1 for key in FIELDS):
        raise InputError("A required column appears twice. Keep one column per field.")
    positions = {key: headers.index(key) for key in FIELDS}
    warnings = list(warnings)
    if len(headers) > len(FIELDS):
        warnings.append(f"{len(headers) - len(FIELDS)} additional column(s) ignored.")
    rows: list[Row] = []
    ids: dict[str, list[Row]] = defaultdict(list)
    blank = 0
    for number, cells in raw[1:]:
        if all(v is None or isinstance(v, str) and not v.strip() for v in cells):
            blank += 1
            continue
        row = Row(number, {})
        if any(v is not None and str(v).strip() for v in cells[len(headers):]):
            row.errors["row"] = "Data extends beyond the header. Check delimiters or extra cells."
        for key, index in positions.items():
            value = cells[index] if index < len(cells) else None
            text = "" if value is None or isinstance(value, Formula) else str(value).strip()
            text = unicodedata.normalize("NFC", text)
            if isinstance(value, Formula):
                row.errors[key] = "Replace the formula or workbook error with a literal value."
            elif not text:
                row.errors[key] = "Required value is missing."
            elif len(text) > FIELD_LIMIT:
                row.errors[key] = f"Shorten to {FIELD_LIMIT} characters or fewer."
            elif any(unicodedata.category(c) in {"Cc", "Cs"} for c in text):
                row.errors[key] = "Remove control characters."
            elif key == "joining_date":
                try:
                    text = joining_date(value)
                except ValueError:
                    row.errors[key] = "Use a real date: YYYY-MM-DD or day/month/year."
            if key == "employee_id" and text:
                ids[text.casefold()].append(row)
            row.values[key] = text[:FIELD_LIMIT]
        rows.append(row)
    for group in ids.values():
        if len(group) > 1:
            for row in group:
                row.duplicate = True
                previous = row.errors.get("employee_id", "")
                row.errors["employee_id"] = (previous + " Duplicate ID; make every ID unique.").strip()
    return Validation(rows, blank, warnings)
