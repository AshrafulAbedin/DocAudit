"""Spreadsheets (XLSX, XLS, CSV): one `Sheet` per worksheet, each stored as one page.

Usage:
    with open_spreadsheet(path, file_type) as book:
        for page_no, sheet in enumerate(book.sheets(), start=1):
            page = sheet_to_page(sheet, page_no)
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol

from app.db.enums import FileType
from app.pipeline.ingest.csv_file import CsvFile
from app.pipeline.ingest.errors import UnsupportedFileError
from app.pipeline.ingest.excel import XlsFile, XlsxFile
from app.pipeline.ingest.table import Sheet

SPREADSHEET_TYPES = frozenset({FileType.XLSX, FileType.XLS, FileType.CSV})


class SpreadsheetFile(Protocol):
    sheet_count: int

    def sheets(self) -> Iterator[Sheet]: ...

    def close(self) -> None: ...


@contextmanager
def open_spreadsheet(
    path: Path, file_type: FileType, *, csv_fallback_encoding: str = "cp1252"
) -> Iterator[SpreadsheetFile]:
    book: SpreadsheetFile
    if file_type is FileType.XLSX:
        book = XlsxFile(path)
    elif file_type is FileType.XLS:
        book = XlsFile(path)
    elif file_type is FileType.CSV:
        book = CsvFile(path, fallback_encoding=csv_fallback_encoding)
    else:
        raise UnsupportedFileError
    try:
        yield book
    finally:
        book.close()
