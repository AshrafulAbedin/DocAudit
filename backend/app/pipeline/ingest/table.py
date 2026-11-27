"""What the spreadsheet readers share: the `Sheet` they produce, cell formatting, header-row
detection, size limits, and turning a sheet into a `PageResult`.

Cells are read as the values the file stores, never through pandas: pandas would turn money
into `float` (rule 2) and invoice numbers like "00123" into 123 (rule 1). Numbers are written
as the shortest decimal that round-trips the stored binary value, which is the number the
user typed (1150.5, not 1150.4999999999998).
"""

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from app.db.enums import PageMethod
from app.pipeline.ingest.errors import SpreadsheetTooLargeError
from app.pipeline.ingest.result import PageResult
from app.pipeline.ingest.text import clean_text

MAX_SHEETS = 500
MAX_CELLS = 1_000_000  # non-empty cells kept per file (memory: they become page text)
MAX_SCANNED_CELLS = 20_000_000  # cells looked at, empty ones included (time)
HEADER_SCAN_ROWS = 20
HEADER_MIN_FILLED = 2
HEADER_MIN_WIDTH_SHARE = 0.5  # the header spans at least half of the table's width...
HEADER_MIN_TEXT_SHARE = 0.8  # ...and is mostly labels, not numbers or dates

Row = tuple[int, list[str]]  # (1-based row number in the source, cell texts)

_QUOTED_OR_ESCAPED = re.compile(r'"[^"]*"|\\.')
# Digits with thousands separators, including the Swiss apostrophe (straight or typographic).
_NUMBER_LIKE = re.compile(r"^[\s(+\-$€£¥]*\d[\d\s.,'’]*%?\)?\s*[A-Z]{0,3}$")  # noqa: RUF001
_DATE_LIKE = re.compile(r"^\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}([ T]\d{1,2}:\d{2}(:\d{2})?)?$")


@dataclass(slots=True)
class Sheet:
    name: str | None  # None for CSV (no sheets)
    rows: list[Row]  # non-empty rows only, trailing empty cells trimmed
    hidden: bool = False
    info: dict[str, Any] = field(default_factory=dict)  # e.g. CSV encoding and delimiter


class CellBudget:
    """Counts cells across a whole file and stops reading once a limit is passed: a file
    with a million formatted-but-empty rows must not keep a worker busy for hours."""

    def __init__(self) -> None:
        self.kept = 0
        self.scanned = 0

    def row(self, scanned: int, kept: int) -> None:
        self.scanned += scanned
        self.kept += kept
        if self.kept > MAX_CELLS:
            raise SpreadsheetTooLargeError(f"The spreadsheet has more than {MAX_CELLS:,} cells")
        if self.scanned > MAX_SCANNED_CELLS:
            raise SpreadsheetTooLargeError("The spreadsheet is too large to process")


def check_sheet_count(count: int) -> None:
    if count > MAX_SHEETS:
        raise SpreadsheetTooLargeError(f"The workbook has more than {MAX_SHEETS} sheets")


def trimmed(cells: Sequence[str]) -> list[str]:
    """Drop trailing empty cells (formatting often extends rows far to the right)."""
    end = len(cells)
    while end and not cells[end - 1].strip():
        end -= 1
    return list(cells[:end])


# --- cells -------------------------------------------------------------------------------


def format_cell(value: object, number_format: str | None = None) -> str:
    """A cell as text, without changing its value. Percent formats are applied (0.15 shown
    as "15%" is what the reader sees); other number formats (thousands separators, currency
    symbols, decimals shown) are not, because they only change how a value looks."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return format_number(value, number_format)
    if isinstance(value, Decimal):
        return plain_decimal(value)
    if isinstance(value, datetime):
        if value.time() == time(0):
            return value.date().isoformat()
        return value.isoformat(sep=" ")
    if isinstance(value, date | time):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    return str(value)


def format_number(value: float, number_format: str | None = None) -> str:
    if not math.isfinite(value):
        return str(value)
    number = Decimal(repr(value))  # shortest round-trip representation: what was typed
    if number_format and is_percent_format(number_format):
        return plain_decimal(number * 100) + "%"
    return plain_decimal(number)


def plain_decimal(number: Decimal) -> str:
    """No exponent, no trailing zeros: Decimal("1.150E+3") -> "1150"."""
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in {"-0", ""} else text


def is_percent_format(number_format: str) -> bool:
    return "%" in _QUOTED_OR_ESCAPED.sub("", number_format)


# --- header row --------------------------------------------------------------------------


def looks_like_value(text: str) -> bool:
    """Numbers, amounts and dates: what data rows hold and header rows don't."""
    text = text.strip()
    return bool(_NUMBER_LIKE.match(text) or _DATE_LIKE.match(text))


def detect_header(rows: Sequence[Row]) -> int | None:
    """Row number of the header: the first row (among the first few) that spans most of the
    table and is mostly text labels. Title rows ("ACME export") are too narrow; data rows
    hold numbers and dates. None when no row qualifies (e.g. a form-like sheet)."""
    sample = rows[:HEADER_SCAN_ROWS]
    width = max((sum(bool(c.strip()) for c in cells) for _, cells in sample), default=0)
    for row_no, cells in sample:
        filled = [c for c in cells if c.strip()]
        if len(filled) < HEADER_MIN_FILLED or len(filled) < HEADER_MIN_WIDTH_SHARE * width:
            continue
        labels = sum(not looks_like_value(c) for c in filled)
        if labels / len(filled) >= HEADER_MIN_TEXT_SHARE:
            return row_no
    return None


# --- sheet -> page -----------------------------------------------------------------------


def sheet_to_page(sheet: Sheet, page_no: int) -> PageResult:
    """Page text: one line per non-empty row, cells separated by tabs.

    Cells are cleaned one by one (not the whole text): stripping the text would eat the
    leading tabs of a first row that starts with empty cells and shift its columns.
    """
    lines = ["\t".join(_one_line(cell) for cell in cells).rstrip("\t") for _, cells in sheet.rows]
    header = detect_header(sheet.rows)
    preprocess: dict[str, Any] = {
        "header_row": header,
        "rows": len(sheet.rows),
        "data_rows": sum(row_no > header for row_no, _ in sheet.rows)
        if header is not None
        else len(sheet.rows),
        "columns": max((len(cells) for _, cells in sheet.rows), default=0),
        **sheet.info,
    }
    if sheet.hidden:
        preprocess["hidden"] = True
    return PageResult(
        page_no=page_no,
        text="\n".join(lines),
        method=PageMethod.SPREADSHEET,
        sheet_name=sheet.name,
        preprocess=preprocess,
    )


def _one_line(cell: str) -> str:
    """Clean a cell and keep it on one line (a tab or newline inside it would break the
    row/column layout of the page text)."""
    cell = clean_text(cell)
    return " ".join(cell.split()) if any(ch in cell for ch in "\t\n") else cell
