"""Duplicate detection (DESIGN.md §4): pure matching over candidate invoices.

    DUPLICATE_INVOICE   error    same supplier key + same invoice number key
    POSSIBLE_DUPLICATE  warning  same number, similar supplier ("ACME Supplies" / "Acme Supply")
                                 or similar supplier + same total + dates within 3 days
    DUPLICATE_FILE      info     the same file (sha256) was uploaded before

Only the invoice being checked is flagged (the later one); the earlier one is left alone.
The database narrows the candidates first (services/invoices.py: same number, or same total
near the date); the comparisons here decide.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final

from rapidfuzz import fuzz

from app.pipeline.validate.codes import RuleCode
from app.pipeline.validate.rules import Finding

SUPPLIER_SIMILARITY: Final = 80.0  # token_sort_ratio, 0-100 ("acme supplies" vs "acme supply": 83)
DATE_WINDOW_DAYS: Final = 3


@dataclass(frozen=True, slots=True)
class InvoiceKey:
    invoice_id: uuid.UUID
    document_id: uuid.UUID
    supplier_norm: str | None
    invoice_number_norm: str | None
    total: Decimal | None
    invoice_date: date | None


def supplier_similarity(a: str | None, b: str | None) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 100.0
    return float(fuzz.token_sort_ratio(a, b))


def _close_dates(a: date | None, b: date | None) -> bool:
    return a is not None and b is not None and abs((a - b).days) <= DATE_WINDOW_DAYS


def _related(other: InvoiceKey) -> dict[str, str]:
    return {"invoice_id": str(other.invoice_id), "document_id": str(other.document_id)}


def find_duplicates(invoice: InvoiceKey, candidates: Iterable[InvoiceKey]) -> list[Finding]:
    """At most one finding: the strongest match (exact before possible)."""
    exact: InvoiceKey | None = None
    possible: tuple[InvoiceKey, str] | None = None
    for other in candidates:
        if other.invoice_id == invoice.invoice_id:
            continue
        similarity = supplier_similarity(invoice.supplier_norm, other.supplier_norm)
        same_number = (
            invoice.invoice_number_norm is not None
            and invoice.invoice_number_norm == other.invoice_number_norm
        )
        if same_number and similarity == 100.0:
            exact = exact or other
        elif same_number and similarity >= SUPPLIER_SIMILARITY:
            possible = possible or (other, "same invoice number, similar supplier name")
        elif (
            similarity >= SUPPLIER_SIMILARITY
            and invoice.total is not None
            and invoice.total == other.total
            and _close_dates(invoice.invoice_date, other.invoice_date)
        ):
            possible = possible or (other, "same supplier and total within a few days")

    if exact is not None:
        return [
            Finding(
                RuleCode.DUPLICATE_INVOICE,
                "invoice_number",
                "Another invoice has the same supplier and invoice number",
                details=_related(exact),
            )
        ]
    if possible is not None:
        other, why = possible
        return [
            Finding(
                RuleCode.POSSIBLE_DUPLICATE,
                None,
                f"Possible duplicate: {why}",
                details=_related(other),
            )
        ]
    return []


def duplicate_file_finding(original_document_id: uuid.UUID) -> Finding:
    return Finding(
        RuleCode.DUPLICATE_FILE,
        None,
        "The same file was uploaded before",
        details={"document_id": str(original_document_id)},
    )
