"""The extraction contract (DESIGN.md §3): what the LLM must return for one invoice.

Two halves that must agree (tests/unit/test_extract_schema.py checks it):
  INVOICE_SCHEMA  the JSON schema sent to the API; structured outputs constrain the reply to it
  InvoiceFields   Pydantic models that parse the reply again on our side, because the API
                  does not enforce everything (no numeric ranges, so confidence is checked
                  here) and a fallback model or a test double could still send anything

Every value is a string copied as printed in the document (or null). Turning "1.234,50" into
a Decimal or "14/03/2024" into a date is normalize.py's job, and checking the quote against
the page text is evidence.py's: both deterministic, neither trusted to the model.
"""

import math
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

# Header fields, in the order the prompt describes them. Also the `invoices` columns.
HEADER_FIELDS: Final = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "customer_name",
    "subtotal",
    "tax",
    "discount",
    "shipping",
    "total",
    "currency",
)
LINE_ITEM_FIELDS: Final = ("description", "quantity", "unit_price", "amount")

_NULLABLE_STRING: Final = {"type": ["string", "null"]}
_CONFIDENCE: Final = {"type": "number", "description": "0 to 1; 0 when the value is null"}

INVOICE_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        **{name: {"$ref": "#/$defs/field"} for name in HEADER_FIELDS},
        "line_items": {"type": "array", "items": {"$ref": "#/$defs/line_item"}},
        "warnings": {"type": "array", "items": {"type": "string"}},
    },
    "required": [*HEADER_FIELDS, "line_items", "warnings"],
    "additionalProperties": False,
    "$defs": {
        "evidence": {
            "type": "object",
            "properties": {
                "page": {"type": "integer", "description": "the page tag's number"},
                "quote": {"type": "string", "description": "exact excerpt from that page"},
            },
            "required": ["page", "quote"],
            "additionalProperties": False,
        },
        "field": {
            "type": "object",
            "properties": {
                "value": {**_NULLABLE_STRING, "description": "as printed; null if absent"},
                "confidence": _CONFIDENCE,
                "evidence": {"anyOf": [{"$ref": "#/$defs/evidence"}, {"type": "null"}]},
            },
            "required": ["value", "confidence", "evidence"],
            "additionalProperties": False,
        },
        "line_item": {
            "type": "object",
            "properties": {
                **{name: _NULLABLE_STRING for name in LINE_ITEM_FIELDS},
                "confidence": _CONFIDENCE,
                "evidence": {"anyOf": [{"$ref": "#/$defs/evidence"}, {"type": "null"}]},
            },
            "required": [*LINE_ITEM_FIELDS, "confidence", "evidence"],
            "additionalProperties": False,
        },
    },
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Evidence(_Strict):
    page: int
    quote: str


def _clean_value(value: Any) -> Any:
    """Blank means absent. Surrounding whitespace is not part of a printed value."""
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def _clamp_confidence(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    return min(max(value, 0.0), 1.0)


def _drop_empty_evidence(data: Any) -> Any:
    if isinstance(data, dict):
        evidence = data.get("evidence")
        if isinstance(evidence, dict) and not str(evidence.get("quote") or "").strip():
            data = {**data, "evidence": None}  # a quote of nothing proves nothing
    return data


class ExtractedField(_Strict):
    value: str | None
    confidence: float
    evidence: Evidence | None

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        data = _drop_empty_evidence(data)
        if isinstance(data, dict):
            data = {**data, "value": _clean_value(data.get("value"))}
            if data["value"] is None:  # no value: nothing to be confident about or to prove
                data = {**data, "confidence": 0.0, "evidence": None}
        return data

    @field_validator("confidence")
    @classmethod
    def _check_confidence(cls, value: float) -> float:
        return _clamp_confidence(value)


class ExtractedLineItem(_Strict):
    description: str | None
    quantity: str | None
    unit_price: str | None
    amount: str | None
    confidence: float
    evidence: Evidence | None

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        data = _drop_empty_evidence(data)
        if isinstance(data, dict):
            data = {
                **data,
                **{name: _clean_value(data.get(name)) for name in LINE_ITEM_FIELDS if name in data},
            }
        return data

    @field_validator("confidence")
    @classmethod
    def _check_confidence(cls, value: float) -> float:
        return _clamp_confidence(value)


class InvoiceFields(_Strict):
    invoice_number: ExtractedField
    invoice_date: ExtractedField
    supplier_name: ExtractedField
    customer_name: ExtractedField
    subtotal: ExtractedField
    tax: ExtractedField
    discount: ExtractedField
    shipping: ExtractedField
    total: ExtractedField
    currency: ExtractedField
    line_items: list[ExtractedLineItem]
    warnings: list[str]

    def header(self) -> dict[str, ExtractedField]:
        return {name: getattr(self, name) for name in HEADER_FIELDS}
