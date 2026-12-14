import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from datetime import date, datetime

from .addresses import valid_address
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


def row_fingerprint(cells: tuple, positions: dict[str, int], overflow: bool) -> str:
    items = []
    for key, index in positions.items():
        value = cells[index] if index < len(cells) else None
        items.append((key, type(value).__name__, "" if isinstance(value, Formula) else str(value)))
    content = json.dumps([items, overflow], ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def validate(raw: list[tuple[int, tuple]], warnings: list[str], previous: Validation | None = None) -> Validation:
    headers = [normalize_header(v) for v in raw[0][1]]
    headers = ["email" if h in {"email_address", "employee_email"} else h for h in headers]
    missing = [key for key in FIELDS if key not in headers]
    if missing:
        raise InputError("Missing required columns: " + ", ".join(missing) + ".")
    if any(headers.count(key) != 1 for key in FIELDS):
        raise InputError("A required column appears twice. Keep one column per field.")
    positions = {key: headers.index(key) for key in FIELDS}
    if headers.count("email") > 1:
        raise InputError("Keep only one employee email column.")
    if "email" in headers:
        positions["email"] = headers.index("email")
    warnings = list(warnings)
    if len(headers) > len(positions):
        warnings.append(f"{len(headers) - len(positions)} additional column(s) ignored.")
    cached = {r.fingerprint:r for r in previous.rows if r.fingerprint} if previous else {}
    rows: list[Row] = []
    ids: dict[str, list[Row]] = defaultdict(list)
    blank = 0
    for number, cells in raw[1:]:
        if all(v is None or isinstance(v, str) and not v.strip() for v in cells):
            blank += 1
            continue
        overflow = any(v is not None and str(v).strip() for v in cells[len(headers):])
        fingerprint = row_fingerprint(cells, positions, overflow)
        row = Row(number, {}, fingerprint=fingerprint)
        id_pos = positions["employee_id"]
        id_value = cells[id_pos] if id_pos < len(cells) else None
        if id_value is not None and not isinstance(id_value, Formula) and (identity := str(id_value).strip()):
            ids[unicodedata.normalize("NFC", identity).casefold()].append(row)
        if fingerprint in cached:
            old = cached[fingerprint]
            row.values, row.errors = old.values.copy(), old.errors.copy()
            row.errors.pop("excluded", None)  # A newly submitted roster is authoritative.
            row.type_warnings = old.type_warnings.copy()
            row.recipient, row.email_error, row.id_error = old.recipient, old.email_error, old.id_error
            if old.duplicate:
                row.errors.pop("employee_id", None)
                if old.id_error:
                    row.errors["employee_id"] = old.id_error
            rows.append(row)
            continue
        if overflow:
            row.errors["row"] = "Data extends beyond the header. Check delimiters or extra cells."
        for key, index in positions.items():
            value = cells[index] if index < len(cells) else None
            text = "" if value is None or isinstance(value, Formula) else str(value).strip()
            text = unicodedata.normalize("NFC", text)
            if key == "email":
                if isinstance(value, Formula) or (text and not valid_address(text)):
                    row.email_error = "Invalid email address."
                else:
                    row.recipient = text
                continue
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
            elif (key in {"name","department","role","manager"} and not isinstance(value,str)) or (
                    key=="employee_id" and isinstance(value,(bool,date))):
                row.type_warnings[key] = "Non-text spreadsheet cell. Verify the converted value or store it as text."
            row.values[key] = text[:FIELD_LIMIT]
        row.id_error = row.errors.get("employee_id", "")
        rows.append(row)
    for group in ids.values():
        if len(group) > 1:
            for row in group:
                row.duplicate = True
                row.errors["employee_id"] = (row.id_error + " Duplicate ID; make every ID unique.").strip()
    return Validation(rows, blank, warnings)
