"""Documents for people (API, async): listing, detail, history, pages, reprocessing, deletion."""

import io
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from typing import Final, Literal

import anyio
from PIL import Image
from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.db.enums import DocumentStatus, FileType, InvoiceStatus
from app.db.models import Correction, Document, Invoice, Page, ProcessingEvent, User
from app.pipeline.ingest.image import ImageFile
from app.pipeline.ingest.pdf import PdfFile
from app.pipeline.ingest.result import PageImage
from app.services.documents import DocumentQueue
from app.services.storage import LocalStorage

logger = logging.getLogger(__name__)

PREVIEW_DPI: Final = 110
PREVIEW_MAX_SIDE: Final = 1800
IMAGE_TYPES: Final = frozenset({FileType.PDF, FileType.IMAGE, FileType.TIFF})
TERMINAL: Final = frozenset(
    {DocumentStatus.COMPLETED, DocumentStatus.NEEDS_REVIEW, DocumentStatus.FAILED}
)
MAX_BULK_REPROCESS: Final = 500


def _not_found(what: str = "Document") -> AppError:
    return AppError(ErrorCode.NOT_FOUND, f"{what} not found", status_code=HTTPStatus.NOT_FOUND)


@dataclass(frozen=True, slots=True)
class DocumentFilters:
    status: Sequence[DocumentStatus] = ()
    file_type: Sequence[FileType] = ()
    created_from: datetime | None = None
    created_to: datetime | None = None
    needs_review: bool | None = None
    q: str | None = None  # in the file name
    batch_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class DocumentRow:
    document: Document
    invoice_count: int
    needs_review_count: int


def _counts() -> Select[uuid.UUID, int, int]:
    return select(
        Invoice.document_id,
        func.count(Invoice.id),
        func.count(Invoice.id).filter(Invoice.status == InvoiceStatus.NEEDS_REVIEW),
    ).group_by(Invoice.document_id)


def _conditions(f: DocumentFilters) -> list[ColumnElement[bool]]:
    where: list[ColumnElement[bool]] = []
    if f.status:
        where.append(Document.status.in_(list(f.status)))
    if f.file_type:
        where.append(Document.file_type.in_(list(f.file_type)))
    if f.created_from:
        where.append(Document.created_at >= f.created_from)
    if f.created_to:
        where.append(Document.created_at <= f.created_to)
    if f.needs_review is not None:
        is_review = Document.status == DocumentStatus.NEEDS_REVIEW
        where.append(is_review if f.needs_review else ~is_review)
    if f.q and f.q.strip():
        text = f.q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append(Document.original_filename.ilike(f"%{text}%"))
    if f.batch_id:
        where.append(Document.batch_id == f.batch_id)
    return where


async def _with_counts(db: AsyncSession, documents: Sequence[Document]) -> list[DocumentRow]:
    if not documents:
        return []
    counts = {
        doc_id: (total, review)
        for doc_id, total, review in await db.execute(
            _counts().where(Invoice.document_id.in_([d.id for d in documents]))
        )
    }
    return [DocumentRow(d, *counts.get(d.id, (0, 0))) for d in documents]


async def list_documents(
    db: AsyncSession, filters: DocumentFilters, limit: int, offset: int
) -> tuple[list[DocumentRow], int]:
    where = _conditions(filters)
    total = await db.scalar(select(func.count()).select_from(Document).where(*where)) or 0
    documents = await db.scalars(
        select(Document)
        .where(*where)
        .order_by(Document.created_at.desc(), Document.id)
        .limit(limit)
        .offset(offset)
        .execution_options(populate_existing=True)
    )
    return await _with_counts(db, list(documents)), total


async def get_document(db: AsyncSession, document_id: uuid.UUID) -> DocumentRow:
    # populate_existing: reload columns the database set (updated_at) instead of lazy loading
    document = await db.get(Document, document_id, populate_existing=True)
    if document is None:
        raise _not_found()
    return (await _with_counts(db, [document]))[0]


async def events(
    db: AsyncSession, document_id: uuid.UUID, after_id: int | None = None
) -> list[ProcessingEvent]:
    if await db.get(Document, document_id) is None:
        raise _not_found()
    query = select(ProcessingEvent).where(ProcessingEvent.document_id == document_id)
    if after_id is not None:
        query = query.where(ProcessingEvent.id > after_id)
    return list(await db.scalars(query.order_by(ProcessingEvent.id)))


async def get_page(db: AsyncSession, document_id: uuid.UUID, page_no: int) -> tuple[Page, bool]:
    document = await db.get(Document, document_id)
    if document is None:
        raise _not_found()
    page = await db.scalar(
        select(Page).where(Page.document_id == document_id, Page.page_no == page_no)
    )
    if page is None:
        raise _not_found("Page")
    return page, document.file_type in IMAGE_TYPES


def _png(image: PageImage) -> bytes:
    picture = Image.frombytes("L", (image.width, image.height), image.pixels)
    picture.thumbnail((PREVIEW_MAX_SIDE, PREVIEW_MAX_SIDE))
    out = io.BytesIO()
    picture.save(out, format="PNG", optimize=True)
    return out.getvalue()


def _render(storage: LocalStorage, file_type: FileType, key: str, page_no: int) -> bytes:
    path = storage.path_for(key)
    if file_type is FileType.PDF:
        with PdfFile(path) as pdf:
            return _png(pdf.render(page_no, dpi=PREVIEW_DPI))
    with ImageFile(path) as image:
        return _png(image.frame(page_no))


async def page_image(
    db: AsyncSession, storage: LocalStorage, document_id: uuid.UUID, page_no: int
) -> bytes:
    """A PNG preview of a PDF page or an image frame (grayscale, at most 1800 px a side)."""
    document = await db.get(Document, document_id)
    if document is None:
        raise _not_found()
    if document.file_type not in IMAGE_TYPES:
        raise AppError(
            ErrorCode.NOT_FOUND,
            "Spreadsheets have no page images",
            status_code=HTTPStatus.NOT_FOUND,
        )
    if page_no < 1 or (document.page_count is not None and page_no > document.page_count):
        raise _not_found("Page")
    try:
        return await anyio.to_thread.run_sync(
            _render, storage, document.file_type, document.storage_key, page_no
        )
    except Exception:
        logger.warning("page preview failed", extra={"document_id": str(document_id)})
        raise _not_found("Page image") from None


# --- reprocessing --------------------------------------------------------------------------


async def _has_corrections(db: AsyncSession, document_id: uuid.UUID) -> bool:
    found = await db.scalar(
        select(Correction.id)
        .join(Invoice, Invoice.id == Correction.invoice_id)
        .where(Invoice.document_id == document_id)
        .limit(1)
    )
    return found is not None


def _reset(document: Document, stage: Literal["ingest", "extract"], user: User) -> ProcessingEvent:
    document.status = DocumentStatus.EXTRACTING if stage == "extract" else DocumentStatus.QUEUED
    document.processing_attempts = 0
    document.error_code = None
    document.error_message = None
    document.completed_at = None
    return ProcessingEvent(
        document_id=document.id,
        stage="reprocess",
        message="reprocess requested",
        meta={"from_stage": stage, "user_id": str(user.id)},
    )


async def reprocess(
    db: AsyncSession,
    queue: DocumentQueue,
    document_id: uuid.UUID,
    *,
    from_stage: Literal["ingest", "extract"],
    force: bool,
    user: User,
) -> Document:
    document = await db.get(Document, document_id, with_for_update=True)
    if document is None:
        raise _not_found()
    if document.status not in TERMINAL:
        raise AppError(
            ErrorCode.NOT_REPROCESSABLE,
            "The document is still being processed",
            status_code=HTTPStatus.CONFLICT,
            details={"status": document.status},
        )
    if from_stage == "extract" and (
        document.page_count is None or document.pages_done != document.page_count
    ):
        raise AppError(
            ErrorCode.NOT_REPROCESSABLE,
            "The pages were not fully read; reprocess from ingest",
            status_code=HTTPStatus.CONFLICT,
        )
    if not force and await _has_corrections(db, document_id):
        raise AppError(
            ErrorCode.HAS_CORRECTIONS,
            "Reprocessing replaces the invoices, and their manual corrections would be lost; "
            "send force=true to do it anyway",
            status_code=HTTPStatus.CONFLICT,
        )
    db.add(_reset(document, from_stage, user))
    await db.commit()
    queue.enqueue_processing(document.id)  # after commit
    logger.info("reprocess requested", extra={"document_id": str(document.id)})
    return document


async def reprocess_failed(
    db: AsyncSession, queue: DocumentQueue, *, error_code: str | None, user: User
) -> list[uuid.UUID]:
    query = select(Document).where(Document.status == DocumentStatus.FAILED)
    if error_code:
        query = query.where(Document.error_code == error_code)
    documents = list(
        await db.scalars(
            query.order_by(Document.created_at).limit(MAX_BULK_REPROCESS).with_for_update()
        )
    )
    for document in documents:
        db.add(_reset(document, "ingest", user))
    await db.commit()
    for document in documents:
        queue.enqueue_processing(document.id)
    return [d.id for d in documents]


# --- deletion ------------------------------------------------------------------------------


async def delete_document(
    db: AsyncSession, storage: LocalStorage, document_id: uuid.UUID, *, user: User
) -> None:
    """Permanently delete a document, its cascaded rows (pages, invoices, events, chunks,
    cross-verifications), and its stored file on disk."""
    document = await db.get(Document, document_id, with_for_update=True)
    if document is None:
        raise _not_found()
    storage_key = document.storage_key
    await db.delete(document)
    await db.commit()
    try:
        await anyio.to_thread.run_sync(storage.delete, storage_key)
    except OSError:
        logger.warning(
            "could not remove stored file after document delete",
            extra={"document_id": str(document_id)},
        )
    logger.info(
        "document deleted", extra={"document_id": str(document_id), "user_id": str(user.id)}
    )


# --- live progress (Server-Sent Events) ----------------------------------------------------

POLL_SECONDS: Final = 1.0
HEARTBEAT_SECONDS: Final = 15.0
MAX_STREAM_SECONDS: Final = 600.0  # the browser reconnects (Last-Event-ID) if it's still busy
FINISHED: Final = TERMINAL


def _sse(event: str, data: dict[str, object], event_id: int | None = None) -> str:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


async def stream_progress(
    db: AsyncSession,
    document_id: uuid.UUID,
    *,
    last_event_id: int | None = None,
    poll_seconds: float = POLL_SECONDS,
    max_seconds: float = MAX_STREAM_SECONDS,
) -> AsyncIterator[str]:
    """`event: processing` for each new processing event (id = event id, so a reconnect
    with Last-Event-ID continues after it), `event: status` when status/progress change,
    then `event: done` once the document is finished."""
    started = time.monotonic()
    last_beat = started
    last_status: tuple[object, ...] | None = None
    after = last_event_id or 0
    while True:
        document = await db.get(Document, document_id, populate_existing=True)
        if document is None:
            yield _sse("error", {"code": "NOT_FOUND", "message": "Document not found"})
            return
        # One snapshot per poll, taken before anything is sent: while the generator waits at
        # a `yield`, the row can change, and "finished" must match what was reported.
        state = (document.status, document.pages_done, document.page_count, document.error_code)
        finished = document.status in FINISHED
        rows = await db.scalars(
            select(ProcessingEvent)
            .where(ProcessingEvent.document_id == document_id, ProcessingEvent.id > after)
            .order_by(ProcessingEvent.id)
        )
        for event in rows:
            after = event.id
            yield _sse(
                "processing",
                {
                    "stage": event.stage,
                    "level": event.level,
                    "message": event.message,
                    "meta": event.meta,
                    "created_at": event.created_at.isoformat(),
                },
                event.id,
            )
        if state != last_status:
            last_status = state
            status, pages_done, page_count, error_code = state
            yield _sse(
                "status",
                {
                    "status": status,
                    "pages_done": pages_done,
                    "page_count": page_count,
                    "error_code": error_code,
                },
            )
        await db.commit()  # hands the connection back to the pool between polls
        if finished:
            yield _sse("done", {"status": state[0]})
            return
        now = time.monotonic()
        if now - started >= max_seconds:
            return
        if now - last_beat >= HEARTBEAT_SECONDS:
            last_beat = now
            yield ": keep-alive\n\n"
        await anyio.sleep(poll_seconds)
