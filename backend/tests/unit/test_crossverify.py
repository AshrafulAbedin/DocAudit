"""Cross-verification matching and diffs (pure)."""

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal as D

from app.db.enums import MatchMethod, MatchOutcome
from app.pipeline.crossverify.match import (
    InvoiceSnapshot,
    diff_pair,
    match_invoices,
    summarize,
)


def inv(number: str | None = "INV-1", **changes: object) -> InvoiceSnapshot:
    base = InvoiceSnapshot(
        id=uuid.uuid4(),
        invoice_number=number,
        invoice_number_norm=None if number is None else number.replace("-", "").upper(),
        invoice_date=date(2026, 3, 14),
        supplier_name="ACME Supplies Ltd",
        supplier_norm="acme supplies",
        currency="USD",
        subtotal=D("100.00"),
        tax=D("15.00"),
        discount=None,
        shipping=None,
        total=D("115.00"),
    )
    return replace(base, id=uuid.uuid4(), **changes)  # type: ignore[arg-type]


def test_identical_invoices_match_by_key() -> None:
    (result,) = match_invoices([inv()], [inv()])
    assert (result.method, result.outcome, result.diffs) == (
        MatchMethod.EXACT_KEY,
        MatchOutcome.MATCHED,
        [],
    )


def test_register_without_supplier_still_matches_by_number() -> None:
    (result,) = match_invoices([inv()], [inv(supplier_name=None, supplier_norm=None)])
    assert result.method is MatchMethod.EXACT_KEY
    assert result.outcome is MatchOutcome.MATCHED  # the register has no supplier column


def test_fields_a_document_does_not_have_are_not_differences() -> None:
    register = [inv(subtotal=None, tax=None), inv("INV-2", subtotal=None, tax=None)]
    results = match_invoices([inv(), inv("INV-2")], register)
    assert [r.outcome for r in results] == [MatchOutcome.MATCHED, MatchOutcome.MATCHED]


def test_a_blank_cell_in_a_column_the_document_has_is_a_difference() -> None:
    register = [inv(tax=None), inv("INV-2")]  # INV-2 has tax, so the column exists
    results = match_invoices([inv(), inv("INV-2")], register)
    assert results[0].diffs == [{"field": "tax", "left": "15.00", "right": None}]
    assert results[1].outcome is MatchOutcome.MATCHED


def test_amount_difference_is_reported_with_delta() -> None:
    (result,) = match_invoices([inv()], [inv(total=D("115.50"), tax=D("15.50"))])
    assert result.outcome is MatchOutcome.MISMATCHED
    assert result.diffs == [
        {"field": "tax", "left": "15.00", "right": "15.50", "delta": "0.50"},
        {"field": "total", "left": "115.00", "right": "115.50", "delta": "0.50"},
    ]


def test_money_is_compared_to_the_cent() -> None:
    assert diff_pair(inv(total=D("115.004")), inv(total=D("115.00"))) == []
    assert diff_pair(inv(), inv(total=D("115.01")))[0]["delta"] == "0.01"


def test_value_missing_on_one_side_is_a_difference() -> None:
    diffs = diff_pair(inv(), inv(tax=None))
    assert diffs == [{"field": "tax", "left": "15.00", "right": None}]


def test_fuzzy_number_match() -> None:
    (result,) = match_invoices([inv("INV-00042")], [inv("INV-0042")])
    assert result.method is MatchMethod.FUZZY
    assert result.diffs[0]["field"] == "invoice_number"


def test_fuzzy_match_on_supplier_total_and_date() -> None:
    (result,) = match_invoices(
        [inv("INV-1")], [inv("X-99", supplier_norm="acme supply", invoice_date=date(2026, 3, 16))]
    )
    assert result.method is MatchMethod.FUZZY
    fields = {d["field"] for d in result.diffs}
    assert fields == {"invoice_number", "invoice_date", "supplier_name"}


def test_same_number_from_a_different_supplier_does_not_match() -> None:
    results = match_invoices([inv()], [inv(supplier_name="Globex", supplier_norm="globex")])
    assert [r.outcome for r in results] == [MatchOutcome.MISSING_RIGHT, MatchOutcome.MISSING_LEFT]


def test_missing_on_either_side_and_each_invoice_used_once() -> None:
    left = [inv("A-1"), inv("A-2"), inv("A-3", total=D("1"))]
    right = [inv("A-2"), inv("A-1"), inv("A-1"), inv("B-9", total=D("2"))]
    results = match_invoices(left, right)

    assert [(r.left.invoice_number if r.left else None, r.outcome) for r in results] == [
        ("A-1", MatchOutcome.MATCHED),
        ("A-2", MatchOutcome.MATCHED),
        ("A-3", MatchOutcome.MISSING_RIGHT),
        (None, MatchOutcome.MISSING_LEFT),
        (None, MatchOutcome.MISSING_LEFT),
    ]
    paired_right = [r.right.id for r in results if r.left and r.right]
    assert len(paired_right) == len(set(paired_right))


def test_exact_match_wins_over_a_fuzzy_one() -> None:
    a = inv("INV-1")
    near = inv("INV-11")
    exact = inv("INV-1")
    (first, second) = match_invoices([a], [near, exact])
    assert first.right is exact and first.method is MatchMethod.EXACT_KEY
    assert second.outcome is MatchOutcome.MISSING_LEFT


def test_summary() -> None:
    results = match_invoices([inv("A-1"), inv("A-2")], [inv("A-1", total=D("120.00"))])
    summary = summarize(results)
    assert summary == {
        "matched": 0,
        "mismatched": 1,
        "missing_left": 0,
        "missing_right": 1,
        "pairs": 2,
        "left_total": "230.00",
        "right_total": "120.00",
    }


def test_empty_documents() -> None:
    assert match_invoices([], []) == []
    assert summarize([])["pairs"] == 0
