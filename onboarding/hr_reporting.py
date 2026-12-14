import csv
import io
from collections import Counter, defaultdict

from flask import send_file
from openpyxl import Workbook
from werkzeug.exceptions import NotFound


def department_data(records):
    departments = defaultdict(Counter)
    joining, completions = Counter(), Counter()
    for r in records:
        d = departments[r.row.values["department"] or "(missing)"]
        d["total"] += 1
        d[r.state] += 1
        d["documents"] += bool(r.version)
        d["attempted"] += bool(r.version or r.state == "Failed")
        if "joining_date" not in r.row.errors:
            joining[r.row.values["joining_date"][:7]] += 1
        if r.state == "Completed":
            completions[r.meta["decided"][:7]] += 1
    return (
        sorted(departments.items()),
        sorted(joining.items()),
        sorted(completions.items()),
    )


def export_tables(fmt, filename, sheets):
    def cell(value):
        if not isinstance(value, str):
            return value
        # Invalid roster values can themselves contain characters that XLSX/XML cannot represent.
        text = "".join(
            ch if ch.isprintable() or ch in "\t\r\n" else "\ufffd" for ch in value
        )
        return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text

    def safe(line):
        return tuple(cell(v) for v in line)

    out = io.BytesIO()
    if fmt == "csv":
        text = io.StringIO(newline="")
        csv.writer(text).writerows(safe(line) for line in sheets[0][1])
        out.write(text.getvalue().encode("utf-8-sig"))
        mime = "text/csv"
    elif fmt == "xlsx":
        book = Workbook(write_only=True)
        for title, lines in sheets:
            sheet = book.create_sheet(title)
            for line in lines:
                sheet.append(safe(line))
        book.save(out)
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        raise NotFound()
    out.seek(0)
    return send_file(
        out, as_attachment=True, download_name=filename + "." + fmt, mimetype=mime
    )
