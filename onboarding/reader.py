"""Bounded spreadsheet readers. Neither formulas nor workbook macros are executed."""

import csv
import re
from collections.abc import Iterator
from contextlib import contextmanager
from io import BytesIO, StringIO
from pathlib import Path
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from .models import InputError

MAX_COLUMNS = 64


class Formula:
    """Sentinel for an unevaluated workbook expression or Excel error cell."""


def _csv_rows(data: bytes) -> Iterator[tuple[int, tuple]]:
    try:
        text = data.decode("utf-8-sig")
        if "\0" in text:
            raise InputError("The CSV contains binary content. Export it as UTF-8 CSV.")
        reader = csv.reader(StringIO(text, newline=""), strict=True)
        while True:
            start = reader.line_num + 1
            row = next(reader, None)
            if row is None:
                return
            yield start, tuple(row)
    except (UnicodeDecodeError, csv.Error):
        raise InputError("Could not read the CSV. Use UTF-8 and check quoting and field sizes.") from None


def _cell(cell):
    if cell.data_type in {"f", "e"}:
        return Formula()
    value = cell.value
    if type(value) is int and cell.number_format and re.fullmatch(r"0{2,32}", cell.number_format):
        return str(value).zfill(len(cell.number_format))
    return value


def read_sheet(filename: str, data: bytes, limit: int, accepted: set[str]):
    """Return bounded rows (including the header) and file-level warnings."""
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext not in accepted:
        raise InputError("Choose a supported spreadsheet: " + ", ".join(sorted(accepted)) + ".")
    if not data:
        raise InputError("The spreadsheet is empty.")
    rows = []
    warnings: list[str] = []
    with _source(ext, data, warnings) as source:
        for number, values in source:
            if len(rows) > limit:
                raise InputError(f"Limit: {limit} data rows including blanks. Split the spreadsheet.")
            if len(values) > MAX_COLUMNS:
                raise InputError(f"Limit: {MAX_COLUMNS} columns. Remove unused columns.")
            rows.append((number, values))
    if not rows:
        raise InputError("No header row was found in the spreadsheet.")
    return rows, warnings


@contextmanager
def _source(ext: str, data: bytes, warnings: list[str]):
    if ext == "csv":
        yield _csv_rows(data)
        return
    stream = BytesIO(data)
    book = None
    try:
        with ZipFile(stream) as archive:
            entries = archive.infolist()
            if len(entries) > 256 or sum(i.file_size for i in entries) > 16 * 1024**2:
                raise InputError("Workbook is too large when expanded. Export the data sheet as CSV.")
            names = archive.namelist()
            if len(set(names)) != len(names) or "xl/workbook.xml" not in names:
                raise InputError("This file is not an XLSX workbook.")
            types = fromstring(archive.read("[Content_Types].xml"))
            if not any(node.get("PartName") == "/xl/workbook.xml" and node.get("ContentType") ==
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
                       for node in types):
                raise InputError("Export a standard XLSX workbook, not a macro-enabled workbook or template.")
        stream.seek(0)
        book = load_workbook(stream, read_only=True, data_only=False, keep_links=False)
        if not book.worksheets:
            raise InputError("The workbook has no data worksheets.")
        if len(book.worksheets) > 1:
            warnings.append("Only the first worksheet was read.")
        sheet = book.worksheets[0]
        sheet.reset_dimensions()
        yield ((n, tuple(_cell(c) for c in row)) for n, row in enumerate(sheet.rows, 1))
    except InputError:
        raise
    except (BadZipFile, InvalidFileException, ParseError, DefusedXmlException, KeyError,
            IndexError, ValueError, TypeError, AttributeError, OSError, RuntimeError,
            EOFError, OverflowError, ZlibError):
        raise InputError("Could not read this workbook. Export a fresh, unencrypted XLSX or CSV.") from None
    finally:
        if book is not None:
            book.close()
        stream.close()
