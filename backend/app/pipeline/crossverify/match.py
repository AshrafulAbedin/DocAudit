"""Cross-verification: match the invoices of two documents and diff the matched pairs.

Typical use: an invoice PDF batch against the accounting system's Excel export (PDF↔Excel),
or the supplier's copy against ours (PDF↔PDF).

Matching, strongest first, each invoice used once:
  exact_key  same invoice number key, and the same supplier key (or a supplier missing on
             one side: registers often have no supplier column)
  fuzzy      near-identical number ("INV-0042" / "INV-042", ratio >= 90) with a compatible
             supplier, or a similar supplier + the same total + dates within 3 days
Pairs with any difference are `mismatched`; unpaired invoices are missing on the other side.

Money is compared to the cent: reconciliation, not rounding tolerance. Diffs hold strings
(`delta` = right - left), never floats.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Final

from rapidfuzz import fuzz

from app.db.enums import MatchMethod, MatchOutcome
from app.pipeline.validate.duplicates import supplier_similarity

NUMBER_SIMILARITY: Final = 90.0
SUPPLIER_SIMILARITY: Final = 80.0
DATE_WINDOW_DAYS: Final = 3
CENT: Final = Decimal("0.01")
MONEY_FIELDS: Final = ("subtotal", "tax", "discount", "shipping", "total")


@dataclass(frozen=True, slots=True)
class InvoiceSnapshot:
    id: uuid.UUID
    invoice_number: str | None
    invoice_number_norm: str | None
    invoice_date: date | None
    supplier_name: str | None
    supplier_norm: str | None
    currency: str | None
    subtotal: Decimal | None
    tax: Decimal | None
    discount: Decimal | None
    shipping: Decimal | None
    total: Decimal | None


@dataclass(frozen=True, slots=True)
class PairResult:
    left: InvoiceSnapshot | None
    right: InvoiceSnapshot | None
    method: MatchMethod | None
    outcome: MatchOutcome
    diffs: list[dict[str, Any]]


def _suppliers_compatible(a: InvoiceSnapshot, b: InvoiceSnapshot) -> bool:
    if a.supplier_norm is None or b.supplier_norm is None:
        return True
    return supplier_similarity(a.supplier_norm, b.supplier_norm) >= SUPPLIER_SIMILARITY


def _score(a: InvoiceSnapshot, b: InvoiceSnapshot) -> tuple[MatchMethod, float] | None:
    """How well two invoices match, or None. Higher is better; exact beats fuzzy."""
    if a.invoice_number_norm and a.invoice_number_norm == b.invoice_number_norm:
        if a.supplier_norm == b.supplier_norm or a.supplier_norm is None or b.supplier_norm is None:
            return MatchMethod.EXACT_KEY, 300.0
        if _suppliers_compatible(a, b):
            return MatchMethod.FUZZY, 200.0 + supplier_similarity(a.supplier_norm, b.supplier_norm)
        return None
    if a.invoice_number_norm and b.invoice_number_norm:
        ratio = fuzz.ratio(a.invoice_number_norm, b.invoice_number_norm)
        if ratio >= NUMBER_SIMILARITY and _suppliers_compatible(a, b):
            return MatchMethod.FUZZY, 100.0 + ratio
    if (
        a.total is not None
        and a.total == b.total
        and a.invoice_date is not None
        and b.invoice_date is not None
        and abs((a.invoice_date - b.invoice_date).days) <= DATE_WINDOW_DAYS
        and a.supplier_norm is not None
        and b.supplier_norm is not None
        and supplier_similarity(a.supplier_norm, b.supplier_norm) >= SUPPLIER_SIMILARITY
    ):
        return MatchMethod.FUZZY, supplier_similarity(a.supplier_norm, b.supplier_norm)
    return None


def _money(value: Decimal | None) -> str | None:
    return None if value is None else str(value.quantize(CENT))


# Compared field -> the snapshot attribute that says whether it has a value.
COMPARED: Final = {
    "invoice_number": "invoice_number_norm",
    "invoice_date": "invoice_date",
    "supplier_name": "supplier_norm",
    "currency": "currency",
    **{name: name for name in MONEY_FIELDS},
}


def fields_present(invoices: Sequence[InvoiceSnapshot]) -> frozenset[str]:
    """The fields a document has at all (a register without a tax column has no "tax")."""
    return frozenset(
        name
        for name, attr in COMPARED.items()
        if any(getattr(i, attr) is not None for i in invoices)
    )


def diff_pair(
    left: InvoiceSnapshot, right: InvoiceSnapshot, fields: frozenset[str] | None = None
) -> list[dict[str, Any]]:
    """Differences between two matched invoices, over `fields` (default: all). A value
    missing on one side is a difference; leave out fields one document doesn't have."""
    diffs: list[dict[str, Any]] = []

    def wanted(name: str) -> bool:
        return fields is None or name in fields

    def add(name: str, a: Any, b: Any, delta: str | None = None) -> None:
        entry: dict[str, Any] = {"field": name, "left": a, "right": b}
        if delta is not None:
            entry["delta"] = delta
        diffs.append(entry)

    if wanted("invoice_number") and left.invoice_number_norm != right.invoice_number_norm:
        add("invoice_number", left.invoice_number, right.invoice_number)
    if wanted("invoice_date") and left.invoice_date != right.invoice_date:
        add(
            "invoice_date",
            left.invoice_date.isoformat() if left.invoice_date else None,
            right.invoice_date.isoformat() if right.invoice_date else None,
        )
    if wanted("supplier_name") and (left.supplier_norm or None) != (right.supplier_norm or None):
        add("supplier_name", left.supplier_name, right.supplier_name)
    if wanted("currency") and left.currency != right.currency:
        add("currency", left.currency, right.currency)
    for name in MONEY_FIELDS:
        if not wanted(name):
            continue
        a, b = getattr(left, name), getattr(right, name)
        if a is None and b is None:
            continue
        if a is None or b is None:
            add(name, _money(a), _money(b))
        elif abs(a - b) >= CENT:
            add(name, _money(a), _money(b), _money(b - a))
    return diffs


def match_invoices(
    left: Sequence[InvoiceSnapshot], right: Sequence[InvoiceSnapshot]
) -> list[PairResult]:
    """Greedy best-first pairing; results in left order, then right-only invoices."""
    comparable = fields_present(left) & fields_present(right)
    scored = []
    for i, a in enumerate(left):
        for j, b in enumerate(right):
            if (match := _score(a, b)) is not None:
                scored.append((match[1], -i, -j, i, j, match[0]))
    scored.sort(reverse=True)

    pair_of_left: dict[int, tuple[int, MatchMethod]] = {}
    used_right: set[int] = set()
    for _, _, _, i, j, method in scored:
        if i not in pair_of_left and j not in used_right:
            pair_of_left[i] = (j, method)
            used_right.add(j)

    results: list[PairResult] = []
    for i, a in enumerate(left):
        if i in pair_of_left:
            j, method = pair_of_left[i]
            diffs = diff_pair(a, right[j], comparable)
            outcome = MatchOutcome.MISMATCHED if diffs else MatchOutcome.MATCHED
            results.append(PairResult(a, right[j], method, outcome, diffs))
        else:
            results.append(PairResult(a, None, None, MatchOutcome.MISSING_RIGHT, []))
    for j, b in enumerate(right):
        if j not in used_right:
            results.append(PairResult(None, b, None, MatchOutcome.MISSING_LEFT, []))
    return results


def summarize(results: Sequence[PairResult]) -> dict[str, Any]:
    counts = {outcome.value: 0 for outcome in MatchOutcome}
    for result in results:
        counts[result.outcome.value] += 1

    def total(side: str) -> str:
        values = [getattr(r, side).total for r in results if getattr(r, side) is not None]
        return str(sum((v for v in values if v is not None), Decimal(0)).quantize(CENT))

    return {
        **counts,
        "pairs": len(results),
        "left_total": total("left"),
        "right_total": total("right"),
    }
