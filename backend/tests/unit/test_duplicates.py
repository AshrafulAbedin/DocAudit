"""Duplicate matching (pure part). The database narrowing is covered in the integration
tests of services/invoices.py."""

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal as D

import pytest

from app.pipeline.validate.codes import RuleCode
from app.pipeline.validate.duplicates import (
    SUPPLIER_SIMILARITY,
    InvoiceKey,
    duplicate_file_finding,
    find_duplicates,
    supplier_similarity,
)

DOC_A, DOC_B = uuid.uuid4(), uuid.uuid4()
NEW = InvoiceKey(uuid.uuid4(), DOC_B, "acme supplies", "INV1", D("486.45"), date(2026, 3, 14))


def other(**changes: object) -> InvoiceKey:
    return replace(NEW, invoice_id=uuid.uuid4(), document_id=DOC_A, **changes)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("candidate", "expected"),
    [
        pytest.param(other(), RuleCode.DUPLICATE_INVOICE, id="same supplier and number"),
        pytest.param(
            other(total=D("1.00"), invoice_date=date(2020, 1, 1)),
            RuleCode.DUPLICATE_INVOICE,
            id="same key, different amounts: still a duplicate number",
        ),
        pytest.param(
            other(supplier_norm="acme supply"),
            RuleCode.POSSIBLE_DUPLICATE,
            id="same number, similar supplier",
        ),
        pytest.param(
            other(invoice_number_norm="INV2", invoice_date=date(2026, 3, 16)),
            RuleCode.POSSIBLE_DUPLICATE,
            id="same supplier and total, 2 days apart",
        ),
        pytest.param(
            other(invoice_number_norm=None),
            RuleCode.POSSIBLE_DUPLICATE,
            id="number unreadable, same supplier/total/date",
        ),
        pytest.param(
            other(invoice_number_norm="INV2", invoice_date=date(2026, 3, 20)),
            None,
            id="same total but 6 days apart",
        ),
        pytest.param(
            other(invoice_number_norm="INV2", total=D("486.46")),
            None,
            id="different total",
        ),
        pytest.param(other(supplier_norm="globex"), None, id="same number, other supplier"),
        pytest.param(other(supplier_norm=None), None, id="supplier unknown"),
    ],
)
def test_matching(candidate: InvoiceKey, expected: RuleCode | None) -> None:
    findings = find_duplicates(NEW, [candidate])
    assert [f.code for f in findings] == ([] if expected is None else [expected])
    if findings:
        assert findings[0].details == {
            "invoice_id": str(candidate.invoice_id),
            "document_id": str(DOC_A),
        }


def test_the_invoice_itself_is_not_its_duplicate() -> None:
    assert find_duplicates(NEW, [NEW]) == []


def test_exact_beats_possible() -> None:
    findings = find_duplicates(NEW, [other(supplier_norm="acme supply"), other()])
    assert [f.code for f in findings] == [RuleCode.DUPLICATE_INVOICE]


def test_no_number_and_no_candidates() -> None:
    assert find_duplicates(replace(NEW, invoice_number_norm=None), []) == []


@pytest.mark.parametrize(
    ("a", "b", "similar"),
    [
        ("acme supplies", "acme supplies", True),
        ("acme supplies", "supplies acme", True),  # word order
        ("acme supplies", "acme supply", True),
        ("acme supplies", "acme", False),
        ("northwind traders", "acme supplies", False),
    ],
)
def test_supplier_similarity(a: str, b: str, similar: bool) -> None:
    assert (supplier_similarity(a, b) >= SUPPLIER_SIMILARITY) is similar


def test_duplicate_file() -> None:
    finding = duplicate_file_finding(DOC_A)
    assert finding.code is RuleCode.DUPLICATE_FILE
    assert finding.details == {"document_id": str(DOC_A)}
