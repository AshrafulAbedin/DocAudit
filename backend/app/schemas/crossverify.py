import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.db.enums import (
    CrossVerificationKind,
    CrossVerificationStatus,
    MatchMethod,
    MatchOutcome,
)
from app.schemas.invoices import InvoiceSummary


class CrossVerificationRequest(BaseModel):
    left_document_id: uuid.UUID
    right_document_id: uuid.UUID


class CrossVerificationResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    position: int
    outcome: MatchOutcome
    match_method: MatchMethod | None
    left_invoice: InvoiceSummary | None
    right_invoice: InvoiceSummary | None
    diffs: list[dict[str, Any]]  # [{field, left, right, delta?}], money as strings


class CrossVerificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    left_document_id: uuid.UUID
    right_document_id: uuid.UUID
    kind: CrossVerificationKind
    status: CrossVerificationStatus
    summary: dict[str, Any]
    created_by: uuid.UUID | None
    created_at: datetime
    completed_at: datetime | None
    results: list[CrossVerificationResultOut] = []
