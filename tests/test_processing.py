from datetime import datetime
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from openpyxl import Workbook

from onboarding.letters import check_template, render_letter
from onboarding.models import FIELDS, InputError
from onboarding.reader import read_sheet
from onboarding.validation import joining_date, validate

SAMPLES = Path(__file__).resolve().parents[1] / "sample_data"


def parse(data: bytes, filename="sheet.csv", limit=20):
    return validate(*read_sheet(filename, data, limit, {"csv", "xlsx"}))


def workbook_bytes(book):
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def test_synthetic_batch():
    result = parse((SAMPLES / "sample_employees.csv").read_bytes())
    report = result.report()
    assert (report["total_records"], report["valid_records"], report["invalid_records"],
            report["duplicate_records"], report["blank_rows_skipped"]) == (6, 2, 4, 2, 1)
    assert [r.number for r in result.rows if r.duplicate] == [4, 5]
    assert report["errors"][-2]["row"] == 7
    with pytest.raises(ValueError):
        result.rows[2].employee()
    employee = result.eligible[0].employee()
    assert employee.employee_id == "0007"
    assert render_letter(check_template("Hi {{name}}: {{ employee_id }}"), employee) == "Hi Avery Example: 0007"


def test_xlsx_native_dates_padding_formula_and_unicode():
    book = Workbook()
    sheet = book.active
    sheet.append(["EMPLOYEE ID", "name", "Department", "role", "joining_date", " manager ", "extra"])
    sheet.append([7, " Zo\u00eb ", "QA", "Tester", datetime(1985, 3, 5), "Lee"])
    sheet["A2"].number_format = "0000"
    sheet.append(["x", "Two", "D", "=1+1", "2020-04-04", None])
    book.create_sheet()
    result = parse(workbook_bytes(book), "book.xlsx")
    employee = result.eligible[0].employee()
    assert (employee.name, employee.employee_id, employee.joining_date) == ("Zo\u00eb", "0007", "1985-03-05")
    assert set(result.rows[1].errors) == {"manager", "role"}
    assert len(result.warnings) == 2


@pytest.mark.parametrize(("data", "name"), [
    (b"", "x.csv"), (b"\xff\xfe", "x.csv"), (b"\0", "x.csv"), (b'"unfinished', "x.csv"),
    (b"Name,Role\nOne,Two", "x.csv"), (b"bad zip", "x.xlsx"), (b"hello", "x.xls"),
    ((",".join(FIELDS) + ",name\n").encode(), "x.csv"),
])
def test_unreadable_inputs(data, name):
    with pytest.raises(InputError):
        parse(data, name)


def test_field_errors_and_row_limits():
    data = (",".join(FIELDS) + "\n,Who,D,R,1/2/2000,M\nx," + "a"*161 + ",D,R,2000-02-01,M,extra").encode()
    result = parse(data)
    assert "employee_id" in result.rows[0].errors
    assert set(result.rows[1].errors) == {"name", "row"}
    with pytest.raises(InputError, match="Limit"):
        parse(data, limit=1)


@pytest.mark.parametrize(("raw", "iso"), [("1/2/1980", "1980-02-01"), ("29-02-2000", "2000-02-29"),
                                            ("1900-01-01", "1900-01-01")])
def test_day_first_and_historical(raw, iso):
    assert joining_date(raw) == iso


@pytest.mark.parametrize("text", [" ", "{{missing}}", "{{ name.upper() }}", "{{name", "bin\0ary"])
def test_template_rejects_bad_input(text):
    with pytest.raises(InputError):
        check_template(text)


def test_substitution_is_not_recursive():
    row = parse((",".join(FIELDS) + "\nX,{{manager}},D,R,2020-01-01,Boss").encode()).eligible[0]
    assert render_letter(check_template("{{name}}"), row.employee()) == "{{manager}}"


def test_wrong_workbook_content_type_and_archive_limits():
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("xl/workbook.xml", "")
        archive.writestr("[Content_Types].xml", "<Types/>")
    with pytest.raises(InputError, match="standard XLSX"):
        parse(stream.getvalue(), "renamed.xlsx")
    with ZipFile(stream, "a") as archive:
        for i in range(256):
            archive.writestr(str(i), "")
    with pytest.raises(InputError, match="too large"):
        parse(stream.getvalue(), "many-parts.xlsx")
