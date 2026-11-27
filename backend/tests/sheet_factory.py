"""Build XLSX / XLS / CSV files in tests (openpyxl, xlwt, msoffcrypto) instead of committing
binary fixtures."""

import io
import zipfile
from collections.abc import Mapping, Sequence
from typing import Any

import msoffcrypto.format.ooxml
import openpyxl
import xlwt

Rows = Sequence[Sequence[Any]]


def make_xlsx(
    sheets: Mapping[str, Rows],
    *,
    hidden: Sequence[str] = (),
    formats: Mapping[tuple[str, str], str] | None = None,
) -> bytes:
    """`formats`: {(sheet, "D4"): "0%"} number formats for single cells."""
    book = openpyxl.Workbook()
    book.remove(book.active)  # type: ignore[arg-type]
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(list(row))
        if name in hidden:
            sheet.sheet_state = "hidden"
    for (name, ref), number_format in (formats or {}).items():
        book[name][ref].number_format = number_format
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def make_xls(
    sheets: Mapping[str, Rows], *, formats: Mapping[tuple[str, int, int], str] | None = None
) -> bytes:
    """`formats`: {(sheet, row, col): "0%"} (0-based row/col), dates need e.g. "YYYY-MM-DD"."""
    book = xlwt.Workbook()
    for name, rows in sheets.items():
        sheet = book.add_sheet(name)
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                number_format = (formats or {}).get((name, r, c))
                if value is None:
                    continue
                if number_format:
                    sheet.write(r, c, value, xlwt.easyxf(num_format_str=number_format))
                else:
                    sheet.write(r, c, value)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def encrypt_xlsx(data: bytes, password: str = "secret") -> bytes:
    """What Excel's "Encrypt with password" produces: an OLE2 file, not a ZIP."""
    out = io.BytesIO()
    msoffcrypto.format.ooxml.OOXMLFile(io.BytesIO(data)).encrypt(password, out)
    return out.getvalue()


def replace_zip_member(data: bytes, name: str, content: bytes) -> bytes:
    """Copy an XLSX, swapping one part (to plant malformed or hostile XML)."""
    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            target.writestr(item, content if item.filename == name else source.read(item))
    return out.getvalue()


def make_csv(
    rows: Rows, *, delimiter: str = ",", encoding: str = "utf-8", newline: str = "\r\n"
) -> bytes:
    import csv

    text = io.StringIO()
    writer = csv.writer(text, delimiter=delimiter, lineterminator=newline)
    writer.writerows(rows)
    return text.getvalue().encode(encoding)


INVOICE_ROWS: Rows = (
    ("Invoice No", "Supplier", "Date", "Amount", "Currency"),
    ("INV-2026-0042", "ACME Supplies Ltd", "2026-11-01", "1150.00", "USD"),
    ("INV-2026-0043", "Globex GmbH", "2026-11-02", "99.50", "EUR"),
)
