"""Validation issue codes (DESIGN.md §4), stored in `validation_issues.rule_code`.

Shared by the evidence check and the normalizers (which report values they can't prove or
read safely) and the rule engine.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from app.db.enums import IssueSeverity


class RuleCode(StrEnum):
    MISSING_REQUIRED_FIELD = "MISSING_REQUIRED_FIELD"
    MISSING_OPTIONAL_FIELD = "MISSING_OPTIONAL_FIELD"
    INVALID_NUMBER = "INVALID_NUMBER"
    AMBIGUOUS_NUMBER = "AMBIGUOUS_NUMBER"
    NEGATIVE_AMOUNT = "NEGATIVE_AMOUNT"
    LINE_AMOUNT_MISMATCH = "LINE_AMOUNT_MISMATCH"
    LINE_SUM_MISMATCH = "LINE_SUM_MISMATCH"
    TOTAL_MISMATCH = "TOTAL_MISMATCH"
    TAX_RATE_UNUSUAL = "TAX_RATE_UNUSUAL"
    INVALID_DATE = "INVALID_DATE"
    AMBIGUOUS_DATE = "AMBIGUOUS_DATE"
    FUTURE_DATE = "FUTURE_DATE"
    UNKNOWN_CURRENCY = "UNKNOWN_CURRENCY"
    AMBIGUOUS_CURRENCY = "AMBIGUOUS_CURRENCY"  # shared symbol read with its configured default
    DUPLICATE_INVOICE = "DUPLICATE_INVOICE"
    POSSIBLE_DUPLICATE = "POSSIBLE_DUPLICATE"
    DUPLICATE_FILE = "DUPLICATE_FILE"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    UNVERIFIED_EVIDENCE = "UNVERIFIED_EVIDENCE"
    SEGMENTATION_UNCERTAIN = "SEGMENTATION_UNCERTAIN"  # page split between invoices guessed


@dataclass(frozen=True, slots=True)
class FieldIssue:
    """A problem with one extracted value, before it becomes a `validation_issues` row."""

    field: str  # "total", "line_items[2].amount" (same paths as `corrections.field_path`)
    code: RuleCode
    message: str  # generic, never document text
    candidates: tuple[str, ...] = ()  # readings a reviewer can choose between


_ERR, _WARN, _INFO = IssueSeverity.ERROR, IssueSeverity.WARNING, IssueSeverity.INFO
SEVERITY: Final[dict[RuleCode, IssueSeverity]] = {
    RuleCode.MISSING_REQUIRED_FIELD: _ERR,
    RuleCode.MISSING_OPTIONAL_FIELD: _INFO,
    RuleCode.INVALID_NUMBER: _ERR,
    RuleCode.AMBIGUOUS_NUMBER: _WARN,
    RuleCode.NEGATIVE_AMOUNT: _WARN,
    RuleCode.LINE_AMOUNT_MISMATCH: _ERR,
    RuleCode.LINE_SUM_MISMATCH: _ERR,
    RuleCode.TOTAL_MISMATCH: _ERR,
    RuleCode.TAX_RATE_UNUSUAL: _WARN,
    RuleCode.INVALID_DATE: _ERR,
    RuleCode.AMBIGUOUS_DATE: _WARN,
    RuleCode.FUTURE_DATE: _WARN,
    RuleCode.UNKNOWN_CURRENCY: _WARN,
    RuleCode.AMBIGUOUS_CURRENCY: _WARN,
    RuleCode.DUPLICATE_INVOICE: _ERR,
    RuleCode.POSSIBLE_DUPLICATE: _WARN,
    RuleCode.DUPLICATE_FILE: _INFO,
    RuleCode.LOW_CONFIDENCE: _WARN,
    RuleCode.UNVERIFIED_EVIDENCE: _WARN,
    RuleCode.SEGMENTATION_UNCERTAIN: _WARN,
}
