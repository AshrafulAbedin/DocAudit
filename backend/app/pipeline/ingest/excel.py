"""Excel workbooks: XLSX with openpyxl, legacy XLS with xlrd. Every sheet, hidden ones too
(marked), in workbook order.

Hostile files:
  * XLSX is a ZIP of XML. The archive's declared sizes are checked before anything is
    decompressed (zip bomb), openpyxl parses XML through defusedxml (entity bombs, XXE), and
    `CellBudget` stops a sheet with millions of rows.
  * A password-protected XLSX is not a ZIP but an encrypted OLE2 container, so upload
    labels it `xls`; it's recognised here by its `EncryptedPackage` stream.
"""

import io
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import ParseError

import openpyxl
import xlrd
from openpyxl.utils.exceptions import InvalidFileException
from xlrd.biffh import XLRDError
from xlrd.compdoc import CompDocError

from app.pipeline.ingest.errors import (
    CorruptedFileError,
    EncryptedFileError,
    SpreadsheetTooLargeError,
    UnsupportedFileError,
)
from app.pipeline.ingest.table import (
    CellBudget,
    Sheet,
    check_sheet_count,
    format_cell,
    format_number,
    trimmed,
)

MAX_UNCOMPRESSED_BYTES = 1024**3  # whole XLSX archive, as declared in the ZIP directory
MAX_COMPRESSION_RATIO = 100  # real XLSX parts compress ~5-20x; bombs 1000x+
RATIO_CHECK_MIN_BYTES = 10 * 1024**2  # small parts may compress very well legitimately

_DAMAGED = "The workbook is damaged and could not be read"
_XLSX_ERRORS = (
    InvalidFileException,
    zipfile.BadZipFile,
    KeyError,
    OSError,
    ValueError,  # includes defusedxml's refusals
    ParseError,
    EOFError,
)
# xlrd reports malformed input with assorted exception types (even AssertionError).
_XLS_ERRORS = (
    CompDocError,
    AssertionError,
    IndexError,
    KeyError,
    ValueError,
    OSError,
    EOFError,
    UnicodeDecodeError,
)
_ENCRYPTED_PACKAGE = "EncryptedPackage".encode("utf-16-le")  # OLE2 stream name


class XlsxFile:
    def __init__(self, path: Path) -> None:
        check_zip_archive(path)
        # A file object, not the path: openpyxl rejects paths whose extension isn't .xlsx,
        # and the type was already decided from the content (rule 9).
        self._source = path.open("rb")
        try:
            self._book: Any = openpyxl.load_workbook(
                self._source, read_only=True, data_only=True, keep_links=False
            )
            self._sheets: list[Any] = list(self._book.worksheets)
        except _XLSX_ERRORS:
            self._source.close()
            raise CorruptedFileError(_DAMAGED) from None
        self.sheet_count = len(self._sheets)
        self._budget = CellBudget()
        try:
            check_sheet_count(self.sheet_count)
        except SpreadsheetTooLargeError:
            self.close()
            raise

    def close(self) -> None:
        self._book.close()
        self._source.close()

    def sheets(self) -> Iterator[Sheet]:
        for worksheet in self._sheets:
            try:
                sheet = self._read(worksheet)
            except _XLSX_ERRORS:
                raise CorruptedFileError(_DAMAGED) from None
            yield sheet

    def _read(self, worksheet: Any) -> Sheet:
        # Read-only mode trusts the file's declared dimensions, which some writers get
        # wrong (rows would be silently skipped): recompute them while reading instead.
        worksheet.reset_dimensions()
        rows = []
        for row_no, cells in enumerate(worksheet.iter_rows(), start=1):
            texts = trimmed(
                [format_cell(c.value, getattr(c, "number_format", None)) for c in cells]
            )
            self._budget.row(scanned=len(cells), kept=sum(bool(t) for t in texts))
            if texts:
                rows.append((row_no, texts))
        return Sheet(
            name=str(worksheet.title),
            rows=rows,
            hidden=worksheet.sheet_state != "visible",
        )


class XlsFile:
    def __init__(self, path: Path) -> None:
        try:
            self._book: Any = xlrd.open_workbook(
                str(path),
                formatting_info=True,  # number formats: needed to recognise percentages
                on_demand=True,  # load one sheet at a time
                logfile=io.StringIO(),  # xlrd prints warnings to stdout otherwise
            )
        except XLRDError as exc:
            raise _xls_open_error(str(exc), path) from None
        except _XLS_ERRORS:
            raise CorruptedFileError(_DAMAGED) from None
        self.sheet_count: int = self._book.nsheets
        self._budget = CellBudget()
        try:
            check_sheet_count(self.sheet_count)
        except SpreadsheetTooLargeError:
            self.close()
            raise

    def close(self) -> None:
        self._book.release_resources()

    def sheets(self) -> Iterator[Sheet]:
        for index in range(self.sheet_count):
            try:
                sheet = self._read(index)
            except (XLRDError, *_XLS_ERRORS):
                raise CorruptedFileError(_DAMAGED) from None
            yield sheet

    def _read(self, index: int) -> Sheet:
        worksheet = self._book.sheet_by_index(index)
        rows = []
        for r in range(worksheet.nrows):
            texts = trimmed([self._cell(worksheet, r, c) for c in range(worksheet.row_len(r))])
            self._budget.row(scanned=worksheet.row_len(r), kept=sum(bool(t) for t in texts))
            if texts:
                rows.append((r + 1, texts))
        sheet = Sheet(name=str(worksheet.name), rows=rows, hidden=worksheet.visibility != 0)
        self._book.unload_sheet(index)
        return sheet

    def _cell(self, worksheet: Any, r: int, c: int) -> str:
        kind = worksheet.cell_type(r, c)
        value = worksheet.cell_value(r, c)
        if kind in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
            return ""
        if kind == xlrd.XL_CELL_TEXT:
            return str(value)
        if kind == xlrd.XL_CELL_BOOLEAN:
            return "TRUE" if value else "FALSE"
        if kind == xlrd.XL_CELL_ERROR:
            return str(xlrd.error_text_from_code.get(value, "#ERROR"))
        if kind == xlrd.XL_CELL_DATE:
            try:
                return format_cell(xlrd.xldate.xldate_as_datetime(value, self._book.datemode))
            except (xlrd.xldate.XLDateError, ValueError, OverflowError):
                pass  # not a valid date after all: show the stored number
        return format_number(float(value), self._number_format(worksheet, r, c))

    def _number_format(self, worksheet: Any, r: int, c: int) -> str | None:
        try:
            xf = self._book.xf_list[worksheet.cell_xf_index(r, c)]
            return str(self._book.format_map[xf.format_key].format_str)
        except (IndexError, KeyError, AttributeError):
            return None


def check_zip_archive(path: Path) -> None:
    """Reject zip bombs from the archive directory, before decompressing anything."""
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
    except (zipfile.BadZipFile, OSError, ValueError):
        raise CorruptedFileError(_DAMAGED) from None
    total = sum(m.file_size for m in members)
    if total > MAX_UNCOMPRESSED_BYTES:
        raise SpreadsheetTooLargeError
    for member in members:
        if (
            member.file_size > RATIO_CHECK_MIN_BYTES
            and member.file_size > MAX_COMPRESSION_RATIO * max(1, member.compress_size)
        ):
            raise SpreadsheetTooLargeError


def has_encrypted_package(path: Path) -> bool:
    """Does this OLE2 file contain an `EncryptedPackage` stream (password-protected XLSX)?"""
    overlap = len(_ENCRYPTED_PACKAGE) - 1
    tail = b""
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            if _ENCRYPTED_PACKAGE in tail + chunk:
                return True
            tail = chunk[-overlap:]
    return False


def _xls_open_error(message: str, path: Path) -> Exception:
    if "encrypted" in message.lower():  # password-protected legacy XLS
        return EncryptedFileError()
    if "Can't find workbook" in message:  # OLE2 file without a workbook stream
        if has_encrypted_package(path):
            return EncryptedFileError()
        return UnsupportedFileError("The file is not an Excel workbook")
    return CorruptedFileError(_DAMAGED)
