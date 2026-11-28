"""Spreadsheet column mapping and row grouping."""

import pytest

from app.pipeline.extract.columns import (
    LLMHeaderMapper,
    header_key,
    map_headers,
    sheet_invoices,
)
from app.pipeline.extract.evidence import verify_evidence
from app.pipeline.extract.llm_client import LLMTimeoutError
from tests.fakes import FakeLLM


def sheet(*rows: list[str]) -> str:
    return "\n".join("\t".join(row) for row in rows)


@pytest.mark.parametrize(
    ("header", "field"),
    [
        ("Invoice No", "invoice_number"),
        ("Invoice #", "invoice_number"),
        ("INV. NO.", "invoice_number"),
        ("Bill No", "invoice_number"),
        ("Invoice Numbr", "invoice_number"),  # fuzzy
        ("Date", "invoice_date"),
        ("Invoice Date", "invoice_date"),
        ("Vendor", "supplier_name"),
        ("Supplier Name", "supplier_name"),
        ("Customer", "customer_name"),
        ("Net Amount", "subtotal"),
        ("VAT", "tax"),
        ("GST", "tax"),
        ("Grand Total", "total"),
        ("Currency", "currency"),
        ("Qty", "quantity"),
        ("Unit Price", "unit_price"),
        ("Description", "description"),
    ],
)
def test_header_synonyms(header: str, field: str) -> None:
    assert map_headers([header, "Total"]).columns.get(0) == field or (
        field == "total" and map_headers([header]).columns == {0: "total"}
    )


def test_header_key() -> None:
    assert header_key("Inv. No.") == "invoice number"
    assert header_key("  QTY ") == "quantity"
    assert header_key("Invoice #") == "invoice number"


def test_amount_is_the_total_in_a_register_and_the_line_amount_with_line_columns() -> None:
    assert map_headers(["Invoice No", "Amount"]).columns == {0: "invoice_number", 1: "total"}
    assert map_headers(["Invoice No", "Description", "Qty", "Amount"]).columns == {
        0: "invoice_number",
        1: "description",
        2: "quantity",
        3: "amount",
    }


def test_each_field_is_used_once_and_unknown_headers_are_reported() -> None:
    cmap = map_headers(["Invoice No", "Total", "Total", "Notes", ""])
    assert cmap.columns == {0: "invoice_number", 1: "total"}
    assert cmap.unmapped == ("Total", "Notes")


def test_llm_maps_only_what_the_rules_could_not_with_lower_confidence() -> None:
    llm = FakeLLM(
        {
            "columns": [
                {"header": "Factura", "field": "invoice_number"},
                {"header": "Importe", "field": "total"},
                {"header": "Notes", "field": None},
            ]
        }
    )
    mapper = LLMHeaderMapper(llm)
    cmap = map_headers(["Factura", "Vendor", "Importe", "Notes"], mapper)

    assert cmap.columns == {0: "invoice_number", 1: "supplier_name", 2: "total"}
    assert cmap.confidence("invoice_number") == 0.75
    assert cmap.confidence("supplier_name") == 1.0
    request = llm.requests[0]
    assert request.purpose == "map_columns_v1" and request.effort == "low"
    assert "Vendor" not in request.user  # already mapped: not sent
    assert mapper.calls == 1


def test_llm_is_not_asked_when_the_rules_found_everything() -> None:
    llm = FakeLLM()
    map_headers(["Invoice No", "Total", "Whatever"], LLMHeaderMapper(llm))
    assert llm.requests == []


def test_llm_failure_leaves_columns_unmapped() -> None:
    cmap = map_headers(["Factura", "Importe"], LLMHeaderMapper(FakeLLM(LLMTimeoutError("t"))))
    assert cmap.columns == {}


def test_llm_cannot_invent_fields_or_headers() -> None:
    llm = FakeLLM(
        {
            "columns": [
                {"header": "Factura", "field": "bank_account"},
                {"header": "Not a header", "field": "total"},
            ]
        }
    )
    cmap = map_headers(["Factura", "Importe"], LLMHeaderMapper(llm))
    assert cmap.columns == {}


# --- rows → invoices -----------------------------------------------------------------------

REGISTER = sheet(
    ["ACME export 2026"],
    ["Invoice No", "Date", "Vendor", "Net", "VAT", "Total", "Currency"],
    ["INV-1", "2026-03-14", "ACME Supplies Ltd", "423", "63.45", "486.45", "USD"],
    ["INV-2", "2026-03-15", "Globex", "100", "15", "115", "USD"],
    ["", "", "", "", "", "", ""],
    ["Total", "", "", "523", "78.45", "601.45", ""],
)


def test_register_one_row_per_invoice() -> None:
    result = sheet_invoices(3, REGISTER)

    assert [inv.row_start for inv in result.invoices] == [3, 4]
    first = result.invoices[0].fields
    assert first.invoice_number.value == "INV-1"
    assert first.total.value == "486.45"
    assert first.tax.value == "63.45"
    assert first.supplier_name.confidence == 1.0
    assert first.total.evidence is not None and first.total.evidence.page == 3
    assert first.customer_name.value is None
    assert first.line_items == []
    assert result.skipped_rows == 1  # the summary "Total" row (empty rows aren't lines)


def test_sheet_rows_pass_the_evidence_check() -> None:
    from dataclasses import dataclass

    @dataclass
    class P:
        page_no: int
        text: str

    result = sheet_invoices(1, REGISTER)
    for invoice in result.invoices:
        checked = verify_evidence(invoice.fields, [P(1, REGISTER)])
        assert checked.issues == ()


LINES = sheet(
    ["Invoice No", "Date", "Supplier", "Description", "Qty", "Unit Price", "Amount", "Total"],
    ["A-1", "14/03/2026", "ACME", "A4 Paper", "10", "24.5", "245", "423"],
    ["", "", "", "Toner", "2", "89", "178", ""],
    ["A-2", "15/03/2026", "Globex", "Chairs", "4", "50", "200", "200"],
)


def test_line_rows_are_grouped_by_invoice_number() -> None:
    result = sheet_invoices(1, LINES)

    assert [(inv.row_start, inv.row_end) for inv in result.invoices] == [(2, 3), (4, 4)]
    first = result.invoices[0].fields
    assert [item.description for item in first.line_items] == ["A4 Paper", "Toner"]
    assert [item.amount for item in first.line_items] == ["245", "178"]
    assert first.total.value == "423"
    assert first.warnings == []


def test_rows_that_disagree_are_flagged() -> None:
    text = sheet(
        ["Invoice No", "Description", "Amount", "Total"],
        ["A-1", "Paper", "10", "30"],
        ["A-1", "Toner", "20", "31"],
    )
    (invoice,) = sheet_invoices(1, text).invoices
    assert invoice.fields.total.value == "30"
    assert invoice.fields.warnings == [
        "rows of this invoice disagree on total; the first row was used"
    ]


def test_sheets_without_header_or_invoice_columns_give_nothing() -> None:
    assert sheet_invoices(1, sheet(["1", "2"], ["3", "4"])).invoices == []
    lookup = sheet(["Code", "Country"], ["BD", "Bangladesh"])
    result = sheet_invoices(1, lookup)
    assert result.invoices == [] and result.column_map is not None


def test_values_are_kept_as_stored() -> None:
    text = sheet(["Invoice No", "Total"], ["00123", "1150.5"])
    (invoice,) = sheet_invoices(1, text).invoices
    assert invoice.fields.invoice_number.value == "00123"  # leading zeros kept
    assert invoice.fields.total.value == "1150.5"  # not "1150.50"
