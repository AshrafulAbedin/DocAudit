"""`processing_events` rows and document status changes made by the worker."""

import uuid
from typing import Any

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.db.enums import DocumentStatus, EventLevel
from app.db.models import Document, ProcessingEvent

# Page numbers listed in an event's meta; beyond this only the count is kept.
MAX_LISTED_PAGES = 100


def new_event(
    document_id: uuid.UUID,
    stage: str,
    message: str,
    *,
    level: EventLevel = EventLevel.INFO,
    meta: dict[str, Any] | None = None,
) -> ProcessingEvent:
    """Messages and meta hold IDs, counts and codes only, never document text (rule 8)."""
    return ProcessingEvent(
        document_id=document_id, stage=stage, level=level, message=message, meta=meta or {}
    )


def set_status(session: Session, document_id: uuid.UUID, status: DocumentStatus) -> None:
    session.execute(update(Document).where(Document.id == document_id).values(status=status))
