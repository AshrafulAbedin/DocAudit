"""Cross-verifications: created by the API (async), computed by a worker (sync)."""

import logging
import uuid
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.db.enums import (
    CrossVerificationKind,
    CrossVerificationStatus,
    DocumentStatus,
    FileType,
    InvoiceStatus,
)
from app.db.models import CrossVerification, CrossVerificationResult, Document, Invoice
from app.db.session import SessionFactory, session_scope
from app.pipeline.crossverify.match import InvoiceSnapshot, match_invoices, summarize
from app.pipeline.ingest.spreadsheet import SPREADSHEET_TYPES

logger = logging.getLogger(__name__)

READY_STATUSES = frozenset({DocumentStatus.COMPLETED, DocumentStatus.NEEDS_REVIEW})


class CrossVerificationQueue(Protocol):
    def enqueue_cross_verification(self, cross_verification_id: uuid.UUID) -> None: ...


def kind_of(left: FileType, right: FileType) -> CrossVerificationKind:
    sheets = (left in SPREADSHEET_TYPES) + (right in SPREADSHEET_TYPES)
    return (
        CrossVerificationKind.PDF_PDF,
        CrossVerificationKind.PDF_EXCEL,
        CrossVerificationKind.EXCEL_EXCEL,
    )[sheets]


# --- API side (async) ------------------------------------------------------------------------


async def create(
    db: AsyncSession,
    queue: CrossVerificationQueue,
    left_id: uuid.UUID,
    right_id: uuid.UUID,
    user_id: uuid.UUID | None,
) -> CrossVerification:
    if left_id == right_id:
        raise AppError(ErrorCode.SAME_DOCUMENT, "Choose two different documents", status_code=422)
    docs = {
        d.id: d
        for d in await db.scalars(select(Document).where(Document.id.in_([left_id, right_id])))
    }
    for doc_id in (left_id, right_id):
        doc = docs.get(doc_id)
        if doc is None:
            raise AppError(
                ErrorCode.NOT_FOUND,
                "Document not found",
                status_code=404,
                details={"id": str(doc_id)},
            )
        if doc.status not in READY_STATUSES:
            raise AppError(
                ErrorCode.DOCUMENT_NOT_READY,
                "The document has not finished processing",
                status_code=409,
                details={"id": str(doc_id), "status": doc.status},
            )
    cv = CrossVerification(
        id=uuid.uuid4(),
        left_document_id=left_id,
        right_document_id=right_id,
        kind=kind_of(docs[left_id].file_type, docs[right_id].file_type),
        created_by=user_id,
    )
    db.add(cv)
    await db.commit()
    await db.refresh(cv)  # server defaults (created_at): no lazy loads on an async session
    queue.enqueue_cross_verification(cv.id)  # after commit: the worker must find the row
    return cv


# --- worker side (sync) ----------------------------------------------------------------------


def _snapshots(session: Session, document_id: uuid.UUID) -> list[InvoiceSnapshot]:
    rows = session.scalars(
        select(Invoice)
        .where(Invoice.document_id == document_id, Invoice.status != InvoiceStatus.REJECTED)
        .order_by(Invoice.seq)
    )
    return [
        InvoiceSnapshot(
            id=row.id,
            invoice_number=row.invoice_number,
            invoice_number_norm=row.invoice_number_norm,
            invoice_date=row.invoice_date,
            supplier_name=row.supplier_name,
            supplier_norm=row.supplier_norm,
            currency=row.currency,
            subtotal=row.subtotal,
            tax=row.tax,
            discount=row.discount,
            shipping=row.shipping,
            total=row.total,
        )
        for row in rows
    ]


def run(cross_verification_id: uuid.UUID, factory: SessionFactory | None = None) -> bool:
    """Compute (or recompute) the results. Idempotent: earlier results are replaced.
    Returns False if the row is gone."""
    with session_scope(factory) as session:
        cv = session.get(CrossVerification, cross_verification_id, with_for_update=True)
        if cv is None:
            return False
        try:
            results = match_invoices(
                _snapshots(session, cv.left_document_id), _snapshots(session, cv.right_document_id)
            )
        except Exception:
            logger.exception("cross-verification failed")
            cv.status = CrossVerificationStatus.FAILED
            cv.summary = {"error": "Unexpected error while comparing"}
            return True
        session.execute(
            delete(CrossVerificationResult).where(
                CrossVerificationResult.cross_verification_id == cv.id
            )
        )
        session.add_all(
            CrossVerificationResult(
                cross_verification_id=cv.id,
                position=position,
                left_invoice_id=result.left.id if result.left else None,
                right_invoice_id=result.right.id if result.right else None,
                match_method=result.method,
                outcome=result.outcome,
                diffs=result.diffs,
            )
            for position, result in enumerate(results, start=1)
        )
        cv.summary = summarize(results)
        cv.status = CrossVerificationStatus.COMPLETED
        cv.completed_at = datetime.now(UTC)
    return True
