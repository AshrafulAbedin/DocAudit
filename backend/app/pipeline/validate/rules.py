"""Validation rules (DESIGN.md §4): deterministic Python over the normalized invoice.

Computed numbers (qty x price, the line sum, subtotal + tax...) only ever appear in a
finding's `expected`; they never replace an extracted value (AGENTS.md rule 1).

Tolerance absorbs rounding, and rounding is per printed figure (half a cent each), not a
percentage of the amount: a 0.5% slack let a 1,100 error on a 284,900 line pass (found by
the evaluation). So:
    line      qty x unit price vs amount     max(0.01, (|qty| + 1) x 0.005)
    sums      lines vs subtotal, parts vs total   max(0.02, 0.01 x number of lines)
A rule that lacks the values it needs is skipped, not failed: a missing value is already
reported by MISSING_* or by the issue that nulled it.

`discount` keeps its printed sign ("-50.00" or "50.00"), so TOTAL_MISMATCH subtracts its
magnitude.
"""

import dataclasses
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Final

from app.core.money import money_text, plain_number
from app.db.enums import DocumentKind, IssueSeverity
from app.pipeline.extract.normalize import NormalizedInvoice
from app.pipeline.validate.codes import SEVERITY, FieldIssue, RuleCode

REQUIRED_FIELDS: Final = ("invoice_number", "invoice_date", "supplier_name", "total", "currency")
OPTIONAL_FIELDS: Final = ("customer_name", "subtotal", "tax")
# A delivery challan lists goods sent, without prices: no amounts or currency are expected.
CHALLAN_REQUIRED_FIELDS: Final = ("invoice_number", "invoice_date", "supplier_name")
CHALLAN_OPTIONAL_FIELDS: Final = ("customer_name",)


def required_fields(kind: DocumentKind = DocumentKind.INVOICE) -> tuple[str, ...]:
    return CHALLAN_REQUIRED_FIELDS if kind is DocumentKind.DELIVERY_CHALLAN else REQUIRED_FIELDS


def optional_fields(kind: DocumentKind = DocumentKind.INVOICE) -> tuple[str, ...]:
    return CHALLAN_OPTIONAL_FIELDS if kind is DocumentKind.DELIVERY_CHALLAN else OPTIONAL_FIELDS


HALF_CENT: Final = Decimal("0.005")
MIN_LINE_TOLERANCE: Final = Decimal("0.01")
MIN_SUM_TOLERANCE: Final = Decimal("0.02")
MAX_TAX_RATE: Final = Decimal("0.30")
MIN_FIELD_CONFIDENCE: Final = 0.7
MIN_OCR_CONFIDENCE: Final = Decimal(60)

# Codes this module computes from the values (re-run after a correction). The others come
# from extraction (evidence, normalizing) or from duplicate detection.
COMPUTED_CODES: Final = frozenset(
    {
        RuleCode.MISSING_REQUIRED_FIELD,
        RuleCode.MISSING_OPTIONAL_FIELD,
        RuleCode.NEGATIVE_AMOUNT,
        RuleCode.LINE_AMOUNT_MISMATCH,
        RuleCode.LINE_SUM_MISMATCH,
        RuleCode.TOTAL_MISMATCH,
        RuleCode.TAX_RATE_UNUSUAL,
        RuleCode.FUTURE_DATE,
    }
)
# Warnings that put an invoice up for review even when not about a required field.
REVIEW_WARNINGS: Final = frozenset(
    {RuleCode.SEGMENTATION_UNCERTAIN, RuleCode.POSSIBLE_DUPLICATE, RuleCode.LOW_CONFIDENCE}
)


@dataclass(frozen=True, slots=True)
class Finding:
    code: RuleCode
    field: str | None
    message: str
    expected: str | None = None
    actual: str | None = None
    details: Mapping[str, Any] = dataclasses.field(default_factory=dict)

    @property
    def severity(self) -> IssueSeverity:
        return SEVERITY[self.code]


def line_tolerance(quantity: Decimal) -> Decimal:
    """The unit price is rounded to half a cent, and that error is multiplied by the
    quantity; the amount adds its own half cent."""
    return max(MIN_LINE_TOLERANCE, (abs(quantity) + 1) * HALF_CENT)


def sum_tolerance(lines: int) -> Decimal:
    """One cent per line (each rounded on its own), at least two."""
    return max(MIN_SUM_TOLERANCE, Decimal("0.01") * lines)


def _text(value: Decimal | None) -> str | None:
    return None if value is None else money_text(value)


def _number(value: Decimal | None) -> str | None:
    return None if value is None else plain_number(value)


def _field_root(path: str | None) -> str | None:
    """ "line_items[2].amount" → "line_items"; "total" → "total"."""
    if path is None:
        return None
    return path.split("[", 1)[0].split(".", 1)[0]


# --- the rules -----------------------------------------------------------------------------


def missing_fields(
    inv: NormalizedInvoice,
    already_reported: set[str],
    kind: DocumentKind = DocumentKind.INVOICE,
) -> Iterable[Finding]:
    for name in required_fields(kind):
        if getattr(inv, name) is None and name not in already_reported:
            # The field name is stored and shown next to the message: don't repeat it here.
            yield Finding(RuleCode.MISSING_REQUIRED_FIELD, name, "Required, but not found")
    for name in optional_fields(kind):
        if getattr(inv, name) is None and name not in already_reported:
            yield Finding(RuleCode.MISSING_OPTIONAL_FIELD, name, "Not on the document")


def negative_amounts(inv: NormalizedInvoice) -> Iterable[Finding]:
    for name in ("subtotal", "tax", "shipping", "total"):
        value: Decimal | None = getattr(inv, name)
        if value is not None and value < 0:
            yield Finding(
                RuleCode.NEGATIVE_AMOUNT,
                name,
                "Negative amount (fine for a credit note)",
                actual=_text(value),
            )
    for i, line in enumerate(inv.line_items):
        if line.amount is not None and line.amount < 0:
            yield Finding(
                RuleCode.NEGATIVE_AMOUNT,
                f"line_items[{i}].amount",
                "Negative line amount (a return or discount line?)",
                actual=_text(line.amount),
            )


def line_math(inv: NormalizedInvoice) -> Iterable[Finding]:
    for i, line in enumerate(inv.line_items):
        if line.quantity is None or line.unit_price is None or line.amount is None:
            continue
        expected = line.quantity * line.unit_price
        # Credit notes print positive quantities and prices with negative amounts: compare
        # magnitudes then (the negative amount itself is reported by NEGATIVE_AMOUNT).
        if line.amount < 0 < expected:
            expected = -expected
        if abs(expected - line.amount) > line_tolerance(line.quantity):
            yield Finding(
                RuleCode.LINE_AMOUNT_MISMATCH,
                f"line_items[{i}].amount",
                "Quantity x unit price does not equal the line amount",
                expected=_text(expected),
                actual=_text(line.amount),
                details={
                    "quantity": _number(line.quantity),
                    "unit_price": _number(line.unit_price),
                },
            )


def line_sum(inv: NormalizedInvoice) -> Iterable[Finding]:
    amounts = [line.amount for line in inv.line_items]
    if inv.subtotal is None or not amounts or any(a is None for a in amounts):
        return
    expected = sum((a for a in amounts if a is not None), Decimal(0))
    if abs(expected - inv.subtotal) > sum_tolerance(len(amounts)):
        yield Finding(
            RuleCode.LINE_SUM_MISMATCH,
            "subtotal",
            "The line amounts do not add up to the subtotal",
            expected=_text(expected),
            actual=_text(inv.subtotal),
            details={"lines": len(amounts)},
        )


def total_math(inv: NormalizedInvoice) -> Iterable[Finding]:
    if inv.subtotal is None or inv.total is None:
        return
    discount = abs(inv.discount) if inv.discount is not None else Decimal(0)
    shipping = inv.shipping if inv.shipping is not None else Decimal(0)
    tax = inv.tax if inv.tax is not None else Decimal(0)
    expected = inv.subtotal + tax - discount + shipping
    if abs(expected - inv.total) <= sum_tolerance(len(inv.line_items)):
        return
    if inv.tax is None:
        return  # tax not printed (or not read): can't tell a mismatch from missing tax
    yield Finding(
        RuleCode.TOTAL_MISMATCH,
        "total",
        "Subtotal + tax - discount + shipping does not equal the total",
        expected=_text(expected),
        actual=_text(inv.total),
        details={
            "subtotal": _text(inv.subtotal),
            "tax": _text(inv.tax),
            "discount": _text(inv.discount),
            "shipping": _text(inv.shipping),
        },
    )


def tax_rate(inv: NormalizedInvoice) -> Iterable[Finding]:
    if inv.tax is None or inv.subtotal is None or inv.subtotal <= 0 or inv.tax < 0:
        return
    rate = inv.tax / inv.subtotal
    if rate > MAX_TAX_RATE:
        yield Finding(
            RuleCode.TAX_RATE_UNUSUAL,
            "tax",
            "Tax is more than 30% of the subtotal",
            actual=f"{(rate * 100).quantize(Decimal('0.01'))}%",
        )


def future_date(inv: NormalizedInvoice, today: date) -> Iterable[Finding]:
    if inv.invoice_date is not None and inv.invoice_date > today:
        yield Finding(
            RuleCode.FUTURE_DATE,
            "invoice_date",
            "The invoice date is in the future",
            actual=inv.invoice_date.isoformat(),
        )


def low_confidence(
    confidence: Mapping[str, float],
    ocr_confidence: Decimal | None,
    kind: DocumentKind = DocumentKind.INVOICE,
) -> Iterable[Finding]:
    for name in required_fields(kind):
        value = confidence.get(name)
        if value is not None and 0 < value < MIN_FIELD_CONFIDENCE:
            yield Finding(
                RuleCode.LOW_CONFIDENCE,
                name,
                "The extraction was not confident about this value",
                actual=f"{value:.2f}",
            )
    if ocr_confidence is not None and ocr_confidence < MIN_OCR_CONFIDENCE:
        yield Finding(
            RuleCode.LOW_CONFIDENCE,
            None,
            "The scan was hard to read (low OCR confidence)",
            actual=str(ocr_confidence),
        )


# --- engine --------------------------------------------------------------------------------


def from_field_issue(issue: FieldIssue) -> Finding:
    details = {"candidates": list(issue.candidates)} if issue.candidates else {}
    return Finding(issue.code, issue.field, issue.message, details=details)


def check_invoice(
    inv: NormalizedInvoice,
    *,
    today: date,
    prior: Sequence[FieldIssue] = (),
    confidence: Mapping[str, float] | None = None,
    ocr_confidence: Decimal | None = None,
    segmentation_uncertain: bool = False,
    kind: DocumentKind = DocumentKind.INVOICE,
) -> list[Finding]:
    """All findings for one invoice: the extraction issues (`prior`: evidence check and
    normalizing) plus every rule. `today` is passed in so results are reproducible."""
    findings = [from_field_issue(issue) for issue in (*prior, *inv.issues)]
    reported = {f.field for f in findings if f.field is not None}
    findings.extend(missing_fields(inv, reported, kind))
    findings.extend(negative_amounts(inv))
    findings.extend(line_math(inv))
    findings.extend(line_sum(inv))
    findings.extend(total_math(inv))
    findings.extend(tax_rate(inv))
    findings.extend(future_date(inv, today))
    findings.extend(low_confidence(confidence or {}, ocr_confidence, kind))
    if segmentation_uncertain:
        findings.append(
            Finding(
                RuleCode.SEGMENTATION_UNCERTAIN,
                None,
                "Where this invoice starts or ends in the file was guessed; check its pages",
            )
        )
    return findings


def needs_review(findings: Iterable[Finding], kind: DocumentKind = DocumentKind.INVOICE) -> bool:
    """DESIGN.md: any error, or any warning on a required field (plus a few invoice-wide
    warnings that make the whole record doubtful)."""
    for finding in findings:
        if finding.severity is IssueSeverity.ERROR:
            return True
        if finding.severity is IssueSeverity.WARNING and (
            _field_root(finding.field) in required_fields(kind) or finding.code in REVIEW_WARNINGS
        ):
            return True
    return False
