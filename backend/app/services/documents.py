"""Document intake: validate uploaded files, store them, record them as `queued`, enqueue."""

import logging
import re
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import PurePath
from typing import BinaryIO, Protocol

import anyio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.db.enums import EventLevel
from app.db.models import Document, ProcessingEvent, UploadBatch
from app.pipeline.ingest.detect import DetectedType, detect_file_type
from app.services.storage import FileTooLargeError, LocalStorage, StoredFile

logger = logging.getLogger(__name__)

MAX_FILENAME_LENGTH = 255
UPLOAD_STAGE = "upload"


class DocumentQueue(Protocol):
    """Where accepted documents are sent for processing (Celery in production)."""

    def enqueue_processing(self, document_id: uuid.UUID) -> None: ...

    def enqueue_cross_verification(self, cross_verification_id: uuid.UUID) -> None: ...


@dataclass(frozen=True, slots=True)
class IncomingFile:
    """An uploaded file, independent of the web framework. `stream` must be seekable."""

    filename: str | None
    stream: BinaryIO


@dataclass(frozen=True, slots=True)
class AcceptedFile:
    document: Document
    duplicate_of: uuid.UUID | None  # earlier document with identical bytes (same sha256)


@dataclass(frozen=True, slots=True)
class RejectedFile:
    filename: str
    code: ErrorCode
    message: str


@dataclass(frozen=True, slots=True)
class UploadResult:
    accepted: list[AcceptedFile]
    rejected: list[RejectedFile]
    batch_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class _Stored:
    filename: str
    detected: DetectedType
    stored: StoredFile


def sanitize_filename(name: str | None) -> str:
    """Display-only filename: no path, no control/bidi characters, at most 255 chars."""
    if not name:
        return "unnamed"
    name = unicodedata.normalize("NFC", name)
    name = re.split(r"[\\/]", name)[-1]  # drop any directory part, Windows or POSIX
    # Category C = control, format (incl. right-to-left override spoofing), unassigned...
    name = "".join(ch for ch in name if not unicodedata.category(ch).startswith("C")).strip()
    if len(name) > MAX_FILENAME_LENGTH:
        suffix = PurePath(name).suffix[:16]
        name = name[: MAX_FILENAME_LENGTH - len(suffix)] + suffix
    return name or "unnamed"


async def create_documents(
    session: AsyncSession,
    storage: LocalStorage,
    queue: DocumentQueue,
    files: Sequence[IncomingFile],
    *,
    max_files: int,
    max_file_bytes: int,
    user_id: uuid.UUID | None = None,
) -> UploadResult:
    """Accept the valid files, reject the rest with a reason, enqueue the accepted ones.

    Raises AppError if there are too many files or if no file at all was accepted.
    """
    if len(files) > max_files:
        raise AppError(
            ErrorCode.TOO_MANY_FILES,
            f"At most {max_files} files per upload, got {len(files)}",
            status_code=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            details={"max_files": max_files, "received": len(files)},
        )

    stored: list[_Stored] = []
    rejected: list[RejectedFile] = []
    try:
        for incoming in files:
            filename = sanitize_filename(incoming.filename)
            # Detection and copying are blocking disk I/O: keep them off the event loop.
            outcome = await anyio.to_thread.run_sync(
                _validate_and_store, storage, incoming.stream, filename, max_file_bytes
            )
            if isinstance(outcome, RejectedFile):
                rejected.append(outcome)
                logger.info("upload file rejected", extra={"error_code": outcome.code})
            else:
                stored.append(outcome)

        if not stored:
            raise _all_rejected_error(rejected)

        batch = UploadBatch(id=uuid.uuid4(), user_id=user_id, file_count=len(stored))
        session.add(batch)
        accepted = await _insert_documents(session, stored, batch.id)
        await session.commit()
    except BaseException:
        await session.rollback()
        for item in stored:  # don't leave orphan files behind
            await anyio.to_thread.run_sync(storage.delete, item.stored.key)
        raise

    for accepted_file in accepted:
        logger.info(
            "document accepted",
            extra={
                "document_id": str(accepted_file.document.id),
                "file_type": accepted_file.document.file_type.value,
                "size_bytes": accepted_file.document.size_bytes,
            },
        )
    # Only after commit: otherwise a fast worker could look for a row that isn't there yet.
    await _enqueue(session, queue, [item.document.id for item in accepted])
    return UploadResult(accepted=accepted, rejected=rejected, batch_id=batch.id)


async def _enqueue(
    session: AsyncSession, queue: DocumentQueue, document_ids: list[uuid.UUID]
) -> None:
    """Hand documents to the workers. A broker outage must not lose the upload: the
    document stays `queued` (stored and committed) and a warning event records it, so it
    can be re-sent by a reprocess.
    """
    failed: list[uuid.UUID] = []
    for document_id in document_ids:
        try:
            await anyio.to_thread.run_sync(queue.enqueue_processing, document_id)
        except Exception:
            logger.exception("could not enqueue document", extra={"document_id": str(document_id)})
            failed.append(document_id)
    if failed:
        session.add_all(
            ProcessingEvent(
                document_id=document_id,
                stage=UPLOAD_STAGE,
                level=EventLevel.WARN,
                message="could not enqueue for processing; reprocess to retry",
            )
            for document_id in failed
        )
        await session.commit()


def _validate_and_store(
    storage: LocalStorage, stream: BinaryIO, filename: str, max_file_bytes: int
) -> _Stored | RejectedFile:
    size = stream.seek(0, 2)
    stream.seek(0)
    if size == 0:
        return RejectedFile(filename, ErrorCode.EMPTY_FILE, "File is empty")
    if size > max_file_bytes:
        return _too_large(filename, max_file_bytes)

    detected = detect_file_type(stream)
    if detected is None:
        return RejectedFile(
            filename,
            ErrorCode.UNSUPPORTED_TYPE,
            "Unsupported file type. Allowed: PDF, JPG, PNG, TIFF, XLSX, XLS, CSV "
            "(checked by content, not by extension)",
        )

    try:
        stored_file = storage.save(stream, extension=detected.extension, max_bytes=max_file_bytes)
    except FileTooLargeError:
        return _too_large(filename, max_file_bytes)
    return _Stored(filename=filename, detected=detected, stored=stored_file)


def _too_large(filename: str, max_file_bytes: int) -> RejectedFile:
    max_mb = max_file_bytes / (1024 * 1024)
    return RejectedFile(filename, ErrorCode.FILE_TOO_LARGE, f"File exceeds {max_mb:g} MB")


def _all_rejected_error(rejected: list[RejectedFile]) -> AppError:
    codes = {item.code for item in rejected}
    code = codes.pop() if len(codes) == 1 else ErrorCode.UPLOAD_REJECTED
    status = {
        ErrorCode.UNSUPPORTED_TYPE: HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
        ErrorCode.FILE_TOO_LARGE: HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
    }.get(code, HTTPStatus.UNPROCESSABLE_ENTITY)
    return AppError(
        code,
        rejected[0].message if len(rejected) == 1 else "No file in the upload was accepted",
        status_code=status,
        details={
            "rejected": [
                {"filename": r.filename, "code": r.code, "message": r.message} for r in rejected
            ]
        },
    )


async def _insert_documents(
    session: AsyncSession, stored: list[_Stored], batch_id: uuid.UUID
) -> list[AcceptedFile]:
    documents = [
        Document(
            id=uuid.uuid4(),  # set now (the column default only fires at flush): used below
            batch_id=batch_id,
            original_filename=item.filename,
            storage_key=item.stored.key,
            sha256=item.stored.sha256,
            mime_type=item.detected.mime_type,
            file_type=item.detected.file_type,
            size_bytes=item.stored.size_bytes,
        )
        for item in stored
    ]
    first_seen = await _earliest_by_sha256(session, {doc.sha256 for doc in documents})

    accepted: list[AcceptedFile] = []
    for doc in documents:
        duplicate_of = first_seen.setdefault(doc.sha256, doc.id)
        accepted.append(AcceptedFile(doc, duplicate_of if duplicate_of != doc.id else None))
        session.add(doc)
        session.add(
            ProcessingEvent(
                document_id=doc.id,
                stage=UPLOAD_STAGE,
                level=EventLevel.INFO,
                message="file accepted and stored",
                meta={
                    "file_type": doc.file_type.value,
                    "size_bytes": doc.size_bytes,
                    "duplicate_of": str(duplicate_of) if duplicate_of != doc.id else None,
                },
            )
        )
    await session.flush()
    return accepted


async def _earliest_by_sha256(session: AsyncSession, hashes: set[str]) -> dict[str, uuid.UUID]:
    """sha256 -> id of the earliest existing document with those exact bytes."""
    rows = await session.execute(
        select(Document.sha256, Document.id)
        .where(Document.sha256.in_(hashes))
        .order_by(Document.created_at, Document.id)
    )
    first: dict[str, uuid.UUID] = {}
    for sha256, document_id in rows:
        first.setdefault(sha256, document_id)
    return first
