"""Evidence check (the hallucination guard): a value survives only if its quote is in the
document and the value is printed there. Everything else becomes null + UNVERIFIED_EVIDENCE."""

from dataclasses import dataclass
from typing import Any

import pytest

from app.pipeline.extract.evidence import (
    EXACT_ONLY_BELOW,
    EvidenceCheck,
    verify_evidence,
)
from app.pipeline.extract.invoice import render_document
from app.pipeline.extract.schema import InvoiceFields
from app.pipeline.validate.codes import RuleCode


@dataclass(frozen=True)
class P:
    page_no: int
    text: str


PAGE_1 = (
    "ACME Supplies Ltd\n"
    "Invoice No: INV-2024-0042\n"
    "Date: 14/03/2024\n"
    "Bill To: Northwind Traders\n\n"
    "Description          Qty   Unit    Amount\n"
    "A4 Paper (box)        10   24.50    245.00\n"
    "Toner HP 26A           2   89.00    178.00\n"
)
PAGE_2 = (
    "Subtotal 423.00\n"
    "VAT 15%   63.45\n"
    "Grand T0TAL amount payable: 486.4S\n"  # OCR noise: zero for O, S for 5
    "Payment in Tk. 1,00,000/- only\n"
)
PAGES = [P(1, PAGE_1), P(2, PAGE_2)]


def ev(value: str | None, quote: str | None = None, page: int = 1) -> dict[str, Any]:
    if value is None:
        return {"value": None, "confidence": 0.0, "evidence": None}
    evidence = None if quote is None else {"page": page, "quote": quote}
    return {"value": value, "confidence": 0.9, "evidence": evidence}


def item(
    description: str | None,
    quantity: str | None,
    unit_price: str | None,
    amount: str | None,
    quote: str | None,
    page: int = 1,
) -> dict[str, Any]:
    return {
        "description": description,
        "quantity": quantity,
        "unit_price": unit_price,
        "amount": amount,
        "confidence": 0.9,
        "evidence": None if quote is None else {"page": page, "quote": quote},
    }


GOOD_ITEMS = [
    item("A4 Paper (box)", "10", "24.50", "245.00", "A4 Paper (box)        10   24.50    245.00"),
    item("Toner HP 26A", "2", "89.00", "178.00", "Toner HP 26A           2   89.00    178.00"),
]


def fields(**overrides: Any) -> InvoiceFields:
    data: dict[str, Any] = {
        "invoice_number": ev("INV-2024-0042", "Invoice No: INV-2024-0042"),
        "invoice_date": ev("14/03/2024", "Date: 14/03/2024"),
        "supplier_name": ev("ACME Supplies Ltd", "ACME Supplies Ltd"),
        "customer_name": ev("Northwind Traders", "Bill To: Northwind Traders"),
        "subtotal": ev("423.00", "Subtotal 423.00", page=2),
        "tax": ev("63.45", "VAT 15%   63.45", page=2),
        "discount": ev(None),
        "shipping": ev(None),
        "total": ev(None),
        "currency": ev(None),
        "line_items": GOOD_ITEMS,
        "warnings": [],
    }
    data.update(overrides)
    return InvoiceFields.model_validate(data)


def issue_reasons(result: Any) -> dict[str, str]:
    return {issue.field: issue.message for issue in result.issues}


# --- genuine values pass -----------------------------------------------------------------


def test_genuine_values_are_all_kept() -> None:
    original = fields()

    result = verify_evidence(original, PAGES)

    assert result.issues == ()
    assert result.fields == original
    assert all(check.verified for check in result.checks.values())
    assert set(result.checks) == {
        "invoice_number",
        "invoice_date",
        "supplier_name",
        "customer_name",
        "subtotal",
        "tax",
        "line_items[0]",
        "line_items[1]",
    }


def test_checks_point_at_the_quote_for_highlighting() -> None:
    result = verify_evidence(fields(), PAGES)

    check = result.checks["invoice_number"]
    assert check.page == 1 and check.score == 100.0
    assert check.start is not None and check.end is not None
    assert PAGE_1[check.start : check.end] == "Invoice No: INV-2024-0042"

    tax = result.checks["tax"]
    assert tax.start is not None and tax.end is not None
    assert PAGE_2[tax.start : tax.end] == "VAT 15%   63.45"


@pytest.mark.parametrize(
    "quote",
    [
        "invoice no: inv-2024-0042",  # case
        "Invoice No:  INV-2024-0042",  # spacing
        "Invoice No:\nINV-2024-0042",  # line break
        "Invoice No: INV" + chr(0x2013) + "2024" + chr(0x2013) + "0042",  # en dashes
    ],
)
def test_harmless_copy_differences_are_accepted(quote: str) -> None:
    result = verify_evidence(fields(invoice_number=ev("INV-2024-0042", quote)), PAGES)
    assert result.checks["invoice_number"].verified
    assert result.fields.invoice_number.value == "INV-2024-0042"


def test_wrong_page_number_is_corrected_not_punished() -> None:
    result = verify_evidence(
        fields(supplier_name=ev("ACME Supplies Ltd", "ACME Supplies Ltd", page=2)), PAGES
    )
    assert result.checks["supplier_name"].page == 1
    evidence = result.fields.supplier_name.evidence
    assert evidence is not None and evidence.page == 1


def test_page_outside_the_segment_still_searches_the_segment() -> None:
    result = verify_evidence(fields(subtotal=ev("423.00", "Subtotal 423.00", page=9)), PAGES)
    assert result.checks["subtotal"].verified and result.checks["subtotal"].page == 2


def test_a_quote_with_the_tag_stand_in_matches_the_original_text() -> None:
    """invoice.py replaces "<" in tag-like text with a stand-in before the model sees it, so
    the model's quote contains the stand-in while the page has "<"."""
    page = P(1, "Ref: <page 3> INV-77\nTotal 10.00")
    seen_by_model = render_document([page])
    stand_in = chr(0x2039)
    assert f"{stand_in}page 3>" in seen_by_model

    data = fields(
        invoice_number=ev("INV-77", f"Ref: {stand_in}page 3> INV-77"),
        invoice_date=ev(None),
        supplier_name=ev(None),
        customer_name=ev(None),
        subtotal=ev(None),
        tax=ev(None),
        line_items=[],
    )
    result = verify_evidence(data, [page])
    assert result.checks["invoice_number"].verified


def test_null_values_are_not_checked() -> None:
    result = verify_evidence(fields(), PAGES)
    assert "total" not in result.checks
    assert result.fields.total.value is None


# --- hallucinations are removed ----------------------------------------------------------


def test_invented_value_with_invented_quote_is_removed() -> None:
    result = verify_evidence(fields(total=ev("486.45", "Total due: 486.45", page=2)), PAGES)

    assert result.fields.total.value is None
    assert result.fields.total.evidence is None
    assert result.fields.total.confidence == 0.0
    check = result.checks["total"]
    assert not check.verified and check.reason == "quote_not_found"
    assert [(i.field, i.code) for i in result.issues] == [("total", RuleCode.UNVERIFIED_EVIDENCE)]


def test_value_not_in_its_quote_is_removed() -> None:
    result = verify_evidence(fields(subtotal=ev("432.00", "Subtotal 423.00", page=2)), PAGES)
    assert result.fields.subtotal.value is None
    assert result.checks["subtotal"].reason == "value_not_in_quote"


def test_quote_that_corrected_the_ocr_cannot_carry_a_value_that_is_not_printed() -> None:
    """The page says "T0TAL ... 486.4S". The model quoted it "cleaned up", so the quote is
    found (fuzzy), the value is in the quote, but "486.45" is not what is printed."""
    quote = "Grand TOTAL amount payable: 486.45"
    result = verify_evidence(fields(total=ev("486.45", quote, page=2)), PAGES)

    check = result.checks["total"]
    assert check.reason == "value_not_in_source"
    assert check.page == 2 and 90.0 <= check.score < 100.0
    assert result.fields.total.value is None


def test_value_copied_with_the_ocr_noise_is_kept() -> None:
    """Copying exactly what is printed is right: normalize.py then reports it as
    INVALID_NUMBER, and the reviewer sees the real text."""
    quote = "Grand T0TAL amount payable: 486.4S"
    result = verify_evidence(fields(total=ev("486.4S", quote, page=2)), PAGES)
    assert result.checks["total"].verified
    assert result.fields.total.value == "486.4S"


def test_value_without_evidence_is_removed() -> None:
    result = verify_evidence(fields(currency=ev("EUR")), PAGES)
    assert result.fields.currency.value is None
    assert result.checks["currency"].reason == "no_evidence"


@pytest.mark.parametrize("quote", ["Tax 63.45", "VAT 63.54", "15% 63.4"])
def test_short_quotes_must_match_exactly(quote: str) -> None:
    assert len(quote) < EXACT_ONLY_BELOW
    result = verify_evidence(fields(tax=ev("63.45", quote, page=2)), PAGES)
    assert result.fields.tax.value is None
    assert result.checks["tax"].reason in {"quote_not_found", "value_not_in_quote"}


def test_value_from_another_document_is_removed() -> None:
    other = "Invoice No: INV-2024-0099"
    result = verify_evidence(fields(invoice_number=ev("INV-2024-0099", other)), PAGES)
    assert result.fields.invoice_number.value is None


def test_issue_messages_never_contain_document_text() -> None:
    result = verify_evidence(
        fields(
            total=ev("999.00", "Total due: 999.00", page=2),
            supplier_name=ev("Globex Corp", "From: Globex Corp"),
        ),
        PAGES,
    )
    assert len(result.issues) == 2
    for issue in result.issues:
        for secret in ("999", "Globex", "ACME", "INV-2024"):
            assert secret not in issue.message


# --- line items --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("column", "claimed"),
    [
        ("quantity", "1"),  # the row says 10: "1" must not match inside "10"
        ("quantity", "0"),
        ("amount", "45.00"),  # inside "245.00"
        ("unit_price", "4.50"),  # inside "24.50"
        ("amount", "245.0"),  # prefix of "245.00"
    ],
)
def test_numbers_must_stand_on_their_own(column: str, claimed: str) -> None:
    values = {
        "description": "A4 Paper (box)",
        "quantity": "10",
        "unit_price": "24.50",
        "amount": "245.00",
    }
    values[column] = claimed
    row = "A4 Paper (box)        10   24.50    245.00"
    result = verify_evidence(fields(line_items=[item(**values, quote=row)]), PAGES)

    line = result.fields.line_items[0]
    assert getattr(line, column) is None
    others = {name: value for name, value in values.items() if name != column}
    for name, value in others.items():
        assert getattr(line, name) == value  # only the unproven column is removed
    assert [i.field for i in result.issues] == [f"line_items[0].{column}"]


def test_invented_line_item_is_emptied_but_kept_for_the_reviewer() -> None:
    invented = item("Stapler", "5", "3.00", "15.00", "Stapler 5 3.00 15.00 extra row")
    result = verify_evidence(fields(line_items=[*GOOD_ITEMS, invented]), PAGES)

    line = result.fields.line_items[2]
    assert (line.description, line.quantity, line.unit_price, line.amount) == (None,) * 4
    assert line.evidence is None and line.confidence == 0.0
    assert result.checks["line_items[2]"].reason == "quote_not_found"
    assert {i.field for i in result.issues} == {
        "line_items[2].description",
        "line_items[2].quantity",
        "line_items[2].unit_price",
        "line_items[2].amount",
    }
    assert result.fields.line_items[:2] == fields().line_items  # genuine rows untouched


def test_line_item_without_evidence_is_emptied() -> None:
    result = verify_evidence(
        fields(line_items=[item("A4 Paper (box)", "10", None, None, None)]), PAGES
    )
    line = result.fields.line_items[0]
    assert line.description is None and line.quantity is None
    assert result.checks["line_items[0]"] == EvidenceCheck(
        False, "no_evidence", None, None, None, 0.0
    )


def test_line_description_may_wrap() -> None:
    page = P(1, "Consulting services for\nMarch 2024 (on site)   1   500.00   500.00")
    quote = "Consulting services for March 2024 (on site)   1   500.00   500.00"
    data = fields(
        invoice_number=ev(None),
        invoice_date=ev(None),
        supplier_name=ev(None),
        customer_name=ev(None),
        subtotal=ev(None),
        tax=ev(None),
        line_items=[
            item("Consulting services for March 2024 (on site)", "1", "500.00", "500.00", quote)
        ],
    )
    result = verify_evidence(data, [page])
    assert result.issues == ()


def test_empty_line_item_is_not_checked() -> None:
    result = verify_evidence(fields(line_items=[item(None, None, None, None, None)]), PAGES)
    assert "line_items[0]" not in result.checks
    assert result.issues == ()


# --- taka --------------------------------------------------------------------------------


def test_taka_amount_as_printed_is_verified() -> None:
    quote = "Payment in Tk. 1,00,000/- only"
    result = verify_evidence(
        fields(total=ev("1,00,000/-", quote, page=2), currency=ev("Tk.", quote, page=2)), PAGES
    )
    assert result.checks["total"].verified
    assert result.checks["currency"].verified


def test_verification_is_deterministic() -> None:
    data = fields(total=ev("486.45", "Grand TOTAL amount payable: 486.45", page=2))
    assert verify_evidence(data, PAGES) == verify_evidence(data, PAGES)
