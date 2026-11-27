"""Shared spreadsheet logic: cell formatting (values never change), header detection,
limits, sheet -> page."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest

from app.db.enums import DocumentErrorCode, PageMethod
from app.pipeline.ingest import table
from app.pipeline.ingest.errors import SpreadsheetTooLargeError
from app.pipeline.ingest.table import (
    CellBudget,
    Sheet,
    detect_header,
    format_cell,
    is_percent_format,
    sheet_to_page,
)


@pytest.mark.parametrize(
    ("value", "number_format", "expected"),
    [
        (None, None, ""),
        ("00123", None, "00123"),  # text stays text: leading zeros kept
        (123, None, "123"),
        (True, None, "TRUE"),
        (False, None, "FALSE"),
        (1150.5, "#,##0.00", "1150.5"),  # display format ignored: same value
        (1150.0, None, "1150"),
        (0.1 + 0.2, None, "0.30000000000000004"),  # stored value, not rounded for looks
        (1234.56, None, "1234.56"),  # shortest repr = what was typed (no 1234.5599999)
        (1e-7, None, "0.0000001"),  # no exponent
        (1.5e16, None, "15000000000000000"),
        (-0.0, None, "0"),
        (0.15, "0%", "15%"),
        (0.075, "0.0%", "7.5%"),
        (0.15, '0.00"%"', "0.15"),  # quoted % is a literal, not a percent format
        (Decimal("1150.500"), None, "1150.5"),
        (datetime(2026, 11, 1), None, "2026-11-01"),
        (datetime(2026, 11, 2, 14, 30), None, "2026-11-02 14:30:00"),
        (date(2026, 11, 1), None, "2026-11-01"),
        (time(9, 5), None, "09:05:00"),
        (timedelta(hours=26), None, "1 day, 2:00:00"),
        ("#DIV/0!", None, "#DIV/0!"),
    ],
)
def test_format_cell(value: object, number_format: str | None, expected: str) -> None:
    assert format_cell(value, number_format) == expected


@pytest.mark.parametrize(
    ("number_format", "expected"),
    [("0%", True), ("0.00%", True), ('0.00"%"', False), ("0.00\\%", False), ("General", False)],
)
def test_is_percent_format(number_format: str, expected: bool) -> None:
    assert is_percent_format(number_format) is expected


def rows(*lines: list[str]) -> list[tuple[int, list[str]]]:
    return [(n, cells) for n, cells in enumerate(lines, start=1)]


@pytest.mark.parametrize(
    ("sheet_rows", "expected"),
    [
        pytest.param(
            rows(["Invoice", "Date", "Amount"], ["INV-1", "2026-11-01", "1,150.00"]),
            1,
            id="first row",
        ),
        pytest.param(
            rows(["ACME export"], [], ["Invoice", "Date", "Amount"], ["INV-1", "2026-11-01", "5"]),
            3,
            id="after a title row",
        ),
        pytest.param(
            rows(["INV-1", "2026-11-01", "1150"], ["INV-2", "2026-11-02", "99.5"]),
            None,
            id="no header: data only",
        ),
        pytest.param(
            rows(["Total", "1150.00"], ["VAT", "150.00"]),
            None,
            id="key-value form",
        ),
        pytest.param(
            rows(["Rechnung", "Datum", "Betrag"], ["RE-1", "01.11.2026", "1.150,00 €"]),
            1,
            id="european formats",
        ),
        pytest.param(rows(), None, id="empty sheet"),
    ],
)
def test_detect_header(sheet_rows: list[tuple[int, list[str]]], expected: int | None) -> None:
    assert detect_header(sheet_rows) == expected


def test_sheet_to_page() -> None:
    sheet = Sheet(
        name="Invoices",
        rows=[
            (1, ["", "", "ACME export"]),  # leading empty cells keep their columns
            (3, ["Invoice", "Note", "Amount"]),
            (4, ["INV-1", "multi\nline\tnote", "1150.5"]),
            (5, ["INV-2", "", "99.5"]),
        ],
        hidden=True,
    )

    page = sheet_to_page(sheet, page_no=2)

    assert page.page_no == 2
    assert page.method is PageMethod.SPREADSHEET
    assert page.sheet_name == "Invoices"
    assert page.text.split("\n") == [
        "\t\tACME export",
        "Invoice\tNote\tAmount",
        "INV-1\tmulti line note\t1150.5",
        "INV-2\t\t99.5",
    ]
    assert page.preprocess == {
        "header_row": 3,
        "rows": 4,
        "data_rows": 2,
        "columns": 3,
        "hidden": True,
    }


def test_sheet_to_page_cleans_cells() -> None:
    sheet = Sheet(name=None, rows=[(1, ["Tot\x00al", "Café "])], info={"delimiter": ";"})

    page = sheet_to_page(sheet, 1)

    assert page.text == "Total\tCafé"
    assert page.preprocess["delimiter"] == ";"


def test_cell_budget_limits_kept_cells(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(table, "MAX_CELLS", 10)
    budget = CellBudget()
    budget.row(scanned=5, kept=5)
    budget.row(scanned=5, kept=5)

    with pytest.raises(SpreadsheetTooLargeError) as info:
        budget.row(scanned=1, kept=1)

    assert info.value.code is DocumentErrorCode.SPREADSHEET_TOO_LARGE


def test_cell_budget_limits_scanned_cells(monkeypatch: pytest.MonkeyPatch) -> None:
    """A million formatted-but-empty rows must not keep the worker busy."""
    monkeypatch.setattr(table, "MAX_SCANNED_CELLS", 100)
    budget = CellBudget()

    with pytest.raises(SpreadsheetTooLargeError):
        for _ in range(11):
            budget.row(scanned=10, kept=0)
