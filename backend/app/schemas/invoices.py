import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.db.enums import DocumentKind, ExtractionMethod, InvoiceStatus, IssueSeverity
from app.schemas.common import Money, Number


class IssueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    invoice_id: uuid.UUID
    rule_code: str
    severity: IssueSeverity
    field: str | None
    message: str
    expected: str | None
    actual: str | None
    details: dict[str, Any]
    resolved: bool
    resolved_by: uuid.UUID | None
    resolved_at: datetime | None
    created_at: datetime


class LineItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    line_no: int
    description: str | None
    quantity: Number | None
    unit_price: Number | None
    amount: Money | None
    raw_values: dict[str, Any]
    confidence: Number | None
    evidence: dict[str, Any] | None


class InvoiceSummary(BaseModel):
    """A row of the invoice list."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    seq: int
    invoice_number: str | None
    invoice_date: date | None
    supplier_name: str | None
    customer_name: str | None
    total: Money | None
    currency: str | None
    document_kind: DocumentKind
    status: InvoiceStatus
    version: int
    created_at: datetime
    updated_at: datetime


class InvoiceOut(InvoiceSummary):
    page_start: int | None
    page_end: int | None
    source_sheet: str | None
    source_row: int | None
    subtotal: Money | None
    tax: Money | None
    discount: Money | None
    shipping: Money | None
    raw_values: dict[str, Any]  # as printed in the document
    field_confidence: dict[str, Any]
    evidence: dict[str, Any]  # field -> {page, quote, start, end}
    extraction_method: ExtractionMethod
    model_name: str | None
    prompt_version: str | None
    warnings: list[str]
    line_items: list[LineItemOut]
    issues: list[IssueOut]


class InvoicePatch(BaseModel):
    """A manual correction. `changes` maps field paths to new values: "total": "1150.00",
    "invoice_date": "2026-03-14", "line_items[2].amount": "245.00", "customer_name": null.
    Money and quantities are strings ("1150.00"), dates ISO (YYYY-MM-DD), currency an
    ISO-4217 code. Send the invoice's `version` in the If-Match header."""

    changes: dict[str, str | None] = Field(default_factory=dict)
    reason: str | None = Field(default=None, max_length=2000)
    status: Literal["reviewed", "rejected"] | None = Field(
        default=None, description="Mark the invoice as checked (or rejected)"
    )


class CorrectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    invoice_id: uuid.UUID
    field_path: str
    old_value: Any
    new_value: Any
    reason: str | None
    user_id: uuid.UUID | None
    invoice_version: int
    created_at: datetime


class ResolveRequest(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class DocumentResults(BaseModel):
    document_id: uuid.UUID
    invoices: list[InvoiceOut]
