"""Validation rules: table-driven, including the edge cases AGENTS.md asks for (null
subtotal, credit notes, rounding)."""

from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from typing import Any

import pytest

from app.db.enums import DocumentKind, IssueSeverity
from app.pipeline.extract.normalize import NormalizedInvoice, NormalizedLineItem
from app.pipeline.validate.codes import SEVERITY, FieldIssue, RuleCode
from app.pipeline.validate.rules import (
    COMPUTED_CODES,
    Finding,
    check_invoice,
    line_tolerance,
    needs_review,
    sum_tolerance,
)

TODAY = date(2026, 11, 28)


def line(qty: str | None, price: str | None, amount: str | None) -> NormalizedLineItem:
    return NormalizedLineItem(
        description="item",
        quantity=None if qty is None else D(qty),
        unit_price=None if price is None else D(price),
        amount=None if amount is None else D(amount),
    )


GOOD_LINES = (line("10", "24.50", "245.00"), line("2", "89.00", "178.00"))


def invoice(**changes: Any) -> NormalizedInvoice:
    base = NormalizedInvoice(
        invoice_number="INV-1",
        invoice_number_norm="INV1",
        invoice_date=date(2026, 3, 14),
        supplier_name="ACME Supplies Ltd",
        supplier_norm="acme supplies",
        customer_name="Northwind",
        subtotal=D("423.00"),
        tax=D("63.45"),
        discount=None,
        shipping=None,
        total=D("486.45"),
        currency="USD",
        line_items=GOOD_LINES,
        issues=(),
        decimal_separator=".",
        date_order="DMY",
    )
    return replace(base, **changes)


def codes(findings: list[Finding]) -> list[RuleCode]:
    return [f.code for f in findings]


def test_a_clean_invoice_has_no_findings() -> None:
    findings = check_invoice(invoice(), today=TODAY)
    assert findings == []
    assert not needs_review(findings)


def test_every_code_has_a_severity() -> None:
    assert set(SEVERITY) == set(RuleCode)


@pytest.mark.parametrize(
    ("quantity", "expected"),
    [(D("1"), D("0.01")), (D("3"), D("0.020")), (D("10"), D("0.055")), (D("-4"), D("0.025"))],
)
def test_line_tolerance(quantity: D, expected: D) -> None:
    assert line_tolerance(quantity) == expected


@pytest.mark.parametrize(("lines", "expected"), [(0, D("0.02")), (2, D("0.02")), (5, D("0.05"))])
def test_sum_tolerance(lines: int, expected: D) -> None:
    assert sum_tolerance(lines) == expected


def test_a_large_line_error_is_not_absorbed() -> None:
    """Found by the evaluation: 3 x 94,600.00 printed as 284,900.00 (1,100 off) passed the
    old 0.5%-of-amount tolerance."""
    big = line("3", "94600.00", "284900.00")
    inv = invoice(line_items=(big,), subtotal=D("284900.00"), tax=D(0), total=D("284900.00"))
    assert RuleCode.LINE_AMOUNT_MISMATCH in codes(check_invoice(inv, today=TODAY))


# --- missing fields ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "code"),
    [
        ("invoice_number", RuleCode.MISSING_REQUIRED_FIELD),
        ("invoice_date", RuleCode.MISSING_REQUIRED_FIELD),
        ("supplier_name", RuleCode.MISSING_REQUIRED_FIELD),
        ("total", RuleCode.MISSING_REQUIRED_FIELD),
        ("currency", RuleCode.MISSING_REQUIRED_FIELD),
        ("customer_name", RuleCode.MISSING_OPTIONAL_FIELD),
        ("subtotal", RuleCode.MISSING_OPTIONAL_FIELD),
        ("tax", RuleCode.MISSING_OPTIONAL_FIELD),
    ],
)
def test_missing_fields(field: str, code: RuleCode) -> None:
    findings = check_invoice(invoice(**{field: None}), today=TODAY)
    assert (code, field) in [(f.code, f.field) for f in findings]
    # The UI shows the field next to the message ("customer_name: customer_name is not...").
    assert all(field not in f.message for f in findings if f.field == field)


def test_a_field_already_reported_is_not_also_missing() -> None:
    prior = [FieldIssue("total", RuleCode.UNVERIFIED_EVIDENCE, "removed")]
    findings = check_invoice(invoice(total=None), today=TODAY, prior=prior)
    assert [(f.code, f.field) for f in findings if f.field == "total"] == [
        (RuleCode.UNVERIFIED_EVIDENCE, "total")
    ]


# --- arithmetic ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lines", "expected_codes"),
    [
        pytest.param(GOOD_LINES, [], id="correct"),
        pytest.param((line("10", "24.50", "245.01"),), [], id="within rounding"),
        pytest.param((line("3", "0.333", "1.00"),), [], id="rounded unit price"),
        pytest.param((line("10", "24.50", "254.00"),), [RuleCode.LINE_AMOUNT_MISMATCH], id="wrong"),
        pytest.param((line(None, "24.50", "245.00"),), [], id="no quantity: skipped"),
        pytest.param((line("10", None, "245.00"),), [], id="no price: skipped"),
        pytest.param(
            (line("-1", "24.50", "-24.50"),),
            [RuleCode.NEGATIVE_AMOUNT] * 3,  # subtotal, total and the line
            id="return",
        ),
    ],
)
def test_line_math(lines: tuple[NormalizedLineItem, ...], expected_codes: list[RuleCode]) -> None:
    subtotal = sum((ln.amount for ln in lines if ln.amount is not None), D(0))
    inv = invoice(line_items=lines, subtotal=subtotal, tax=D(0), total=subtotal)
    assert codes(check_invoice(inv, today=TODAY)) == expected_codes


def test_line_mismatch_reports_the_computed_value_only_as_expected() -> None:
    inv = invoice(line_items=(line("10", "24.50", "254.00"), GOOD_LINES[1]))
    (finding,) = [
        f for f in check_invoice(inv, today=TODAY) if f.code is RuleCode.LINE_AMOUNT_MISMATCH
    ]
    assert finding.field == "line_items[0].amount"
    assert (finding.expected, finding.actual) == ("245.00", "254.00")
    assert inv.line_items[0].amount == D("254.00")  # never "fixed"


@pytest.mark.parametrize(
    ("changes", "expected_codes"),
    [
        pytest.param({}, [], id="lines add up"),
        pytest.param({"subtotal": D("423.01"), "total": D("486.46")}, [], id="rounding"),
        pytest.param(
            {"subtotal": D("432.00"), "total": D("495.45")},
            [RuleCode.LINE_SUM_MISMATCH],
            id="subtotal wrong",
        ),
        pytest.param(
            {"subtotal": None, "total": D("486.45")},
            [RuleCode.MISSING_OPTIONAL_FIELD],
            id="null subtotal: sums skipped",
        ),
        pytest.param({"line_items": ()}, [], id="no lines: skipped"),
        pytest.param(
            {"line_items": (line("10", "24.50", None), GOOD_LINES[1])},
            [],
            id="a line amount missing: skipped",
        ),
    ],
)
def test_line_sum(changes: dict[str, Any], expected_codes: list[RuleCode]) -> None:
    assert codes(check_invoice(invoice(**changes), today=TODAY)) == expected_codes


@pytest.mark.parametrize(
    ("changes", "expected_codes"),
    [
        pytest.param({}, [], id="adds up"),
        pytest.param({"total": D("486.46")}, [], id="one cent rounding"),
        pytest.param({"total": D("490.00")}, [RuleCode.TOTAL_MISMATCH], id="wrong total"),
        pytest.param(
            {"discount": D("20.00"), "shipping": D("10.00"), "total": D("476.45")},
            [],
            id="discount and shipping",
        ),
        pytest.param(
            {"discount": D("-20.00"), "total": D("466.45")}, [], id="discount printed negative"
        ),
        pytest.param(
            {"tax": None, "total": D("486.45")},
            [RuleCode.MISSING_OPTIONAL_FIELD],
            id="no tax read: can't tell",
        ),
        pytest.param(
            {"tax": None, "total": D("423.00")},
            [RuleCode.MISSING_OPTIONAL_FIELD],
            id="no tax and none needed",
        ),
        pytest.param(
            {
                "line_items": (),
                "subtotal": D("1000000.00"),
                "tax": D("150000.00"),
                "total": D("1150004.00"),
            },
            [RuleCode.TOTAL_MISMATCH],
            id="large amount: no percentage slack (4.00 off is an error)",
        ),
    ],
)
def test_total_math(changes: dict[str, Any], expected_codes: list[RuleCode]) -> None:
    assert codes(check_invoice(invoice(**changes), today=TODAY)) == expected_codes


def test_total_mismatch_details() -> None:
    (finding,) = check_invoice(invoice(total=D("490.00")), today=TODAY)
    assert (finding.expected, finding.actual) == ("486.45", "490.00")
    assert finding.severity is IssueSeverity.ERROR


def test_credit_note_is_flagged_but_consistent() -> None:
    credit = invoice(
        line_items=(line("1", "-100.00", "-100.00"),),
        subtotal=D("-100.00"),
        tax=D("-15.00"),
        total=D("-115.00"),
    )
    found = codes(check_invoice(credit, today=TODAY))
    assert set(found) == {RuleCode.NEGATIVE_AMOUNT}
    assert RuleCode.TOTAL_MISMATCH not in found and RuleCode.LINE_SUM_MISMATCH not in found


@pytest.mark.parametrize(
    ("tax", "flagged"),
    [(D("0"), False), (D("63.45"), False), (D("126.90"), False), (D("127.00"), True)],
)
def test_tax_rate(tax: D, flagged: bool) -> None:
    inv = invoice(tax=tax, total=D("423.00") + tax)
    assert (RuleCode.TAX_RATE_UNUSUAL in codes(check_invoice(inv, today=TODAY))) is flagged


# --- dates, confidence, segmentation -------------------------------------------------------


@pytest.mark.parametrize(
    ("invoice_date", "flagged"),
    [(date(2026, 11, 28), False), (date(2026, 11, 29), True), (date(2020, 1, 1), False)],
)
def test_future_date(invoice_date: date, flagged: bool) -> None:
    found = codes(check_invoice(invoice(invoice_date=invoice_date), today=TODAY))
    assert (RuleCode.FUTURE_DATE in found) is flagged


def test_low_confidence_on_required_fields_and_scans() -> None:
    findings = check_invoice(
        invoice(),
        today=TODAY,
        confidence={"total": 0.55, "customer_name": 0.2, "invoice_number": 0.95},
        ocr_confidence=D("48.5"),
    )
    assert [(f.code, f.field) for f in findings] == [
        (RuleCode.LOW_CONFIDENCE, "total"),
        (RuleCode.LOW_CONFIDENCE, None),
    ]
    assert needs_review(findings)


def test_segmentation_uncertain() -> None:
    findings = check_invoice(invoice(), today=TODAY, segmentation_uncertain=True)
    assert codes(findings) == [RuleCode.SEGMENTATION_UNCERTAIN]
    assert needs_review(findings)


def test_normalizer_and_evidence_issues_are_carried_over() -> None:
    inv = invoice(
        issues=(FieldIssue("invoice_date", RuleCode.AMBIGUOUS_DATE, "unclear", ("a", "b")),)
    )
    prior = [FieldIssue("line_items[0].amount", RuleCode.UNVERIFIED_EVIDENCE, "removed")]
    findings = check_invoice(inv, today=TODAY, prior=prior)
    assert [(f.code, f.field) for f in findings] == [
        (RuleCode.UNVERIFIED_EVIDENCE, "line_items[0].amount"),
        (RuleCode.AMBIGUOUS_DATE, "invoice_date"),
    ]
    assert findings[1].details == {"candidates": ["a", "b"]}


# --- review status -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("findings", "expected"),
    [
        ([], False),
        ([Finding(RuleCode.MISSING_OPTIONAL_FIELD, "tax", "")], False),  # info
        ([Finding(RuleCode.TAX_RATE_UNUSUAL, "tax", "")], False),  # warning, optional field
        ([Finding(RuleCode.AMBIGUOUS_DATE, "invoice_date", "")], True),  # warning, required
        ([Finding(RuleCode.UNVERIFIED_EVIDENCE, "line_items[0].amount", "")], False),
        ([Finding(RuleCode.NEGATIVE_AMOUNT, "total", "")], True),  # warning on required total
        ([Finding(RuleCode.TOTAL_MISMATCH, "total", "")], True),  # error
        ([Finding(RuleCode.LINE_AMOUNT_MISMATCH, "line_items[1].amount", "")], True),  # error
        ([Finding(RuleCode.POSSIBLE_DUPLICATE, None, "")], True),
    ],
)
def test_needs_review(findings: list[Finding], expected: bool) -> None:
    assert needs_review(findings) is expected


def test_computed_codes_are_the_rule_engines() -> None:
    assert RuleCode.UNVERIFIED_EVIDENCE not in COMPUTED_CODES
    assert RuleCode.TOTAL_MISMATCH in COMPUTED_CODES


@pytest.mark.parametrize(
    ("line_item", "flagged"),
    [
        pytest.param(line("3", "120.00", "-360.00"), False, id="credit note line: sign only"),
        pytest.param(line("10", "80.10", "-791.00"), True, id="credit note line: wrong amount"),
        pytest.param(line("-3", "120.00", "-360.00"), False, id="negative quantity"),
        pytest.param(line("3", "120.00", "360.00"), False, id="ordinary line"),
    ],
)
def test_line_math_on_credit_notes(line_item: NormalizedLineItem, flagged: bool) -> None:
    amount = line_item.amount or D(0)
    inv = invoice(line_items=(line_item,), subtotal=amount, tax=D(0), total=amount)
    found = codes(check_invoice(inv, today=TODAY))
    assert (RuleCode.LINE_AMOUNT_MISMATCH in found) is flagged


# --- delivery challans: goods without prices -------------------------------------------------


def challan(**changes: Any) -> NormalizedInvoice:
    return invoice(subtotal=None, tax=None, total=None, currency=None, line_items=(), **changes)


def test_a_challan_without_amounts_is_complete() -> None:
    findings = check_invoice(challan(), today=TODAY, kind=DocumentKind.DELIVERY_CHALLAN)

    assert findings == []
    assert not needs_review(findings, DocumentKind.DELIVERY_CHALLAN)


def test_the_same_record_as_an_invoice_is_missing_its_total() -> None:
    findings = check_invoice(challan(), today=TODAY)

    assert {(f.code, f.field) for f in findings} >= {
        (RuleCode.MISSING_REQUIRED_FIELD, "total"),
        (RuleCode.MISSING_REQUIRED_FIELD, "currency"),
    }
    assert needs_review(findings)


@pytest.mark.parametrize("field", ["invoice_number", "invoice_date", "supplier_name"])
def test_a_challan_still_needs_its_number_date_and_sender(field: str) -> None:
    findings = check_invoice(
        challan(**{field: None}), today=TODAY, kind=DocumentKind.DELIVERY_CHALLAN
    )

    assert (RuleCode.MISSING_REQUIRED_FIELD, field) in [(f.code, f.field) for f in findings]
    assert needs_review(findings, DocumentKind.DELIVERY_CHALLAN)


def test_a_challan_without_receiver_is_only_noted() -> None:
    findings = check_invoice(
        challan(customer_name=None), today=TODAY, kind=DocumentKind.DELIVERY_CHALLAN
    )

    assert [(f.code, f.field) for f in findings] == [
        (RuleCode.MISSING_OPTIONAL_FIELD, "customer_name")
    ]
    assert not needs_review(findings, DocumentKind.DELIVERY_CHALLAN)
