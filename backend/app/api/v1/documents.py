import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Header, Path, Query, Response, UploadFile, status
from fastapi.responses import StreamingResponse

from app.api.deps import CurrentUser, DbSession, QueueDep, Reviewer, SettingsDep, StorageDep
from app.db.enums import DocumentStatus, FileType
from app.schemas.common import Page, Pagination, pagination
from app.schemas.documents import (
    DocumentOut,
    EventOut,
    PageOut,
    ReprocessRequest,
    UploadResponse,
)
from app.schemas.errors import ErrorResponse
from app.schemas.invoices import DocumentResults, InvoiceOut
from app.services import document_views, review
from app.services import documents as documents_service

router = APIRouter(prefix="/documents", tags=["documents"])

_ERRORS: dict[int | str, dict[str, Any]] = {
    status.HTTP_413_CONTENT_TOO_LARGE: {
        "model": ErrorResponse,
        "description": "FILE_TOO_LARGE, TOO_MANY_FILES or REQUEST_TOO_LARGE",
    },
    status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: {
        "model": ErrorResponse,
        "description": "UNSUPPORTED_TYPE: no file had a supported type",
    },
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        "model": ErrorResponse,
        "description": "VALIDATION_ERROR, EMPTY_FILE or UPLOAD_REJECTED",
    },
}


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=UploadResponse,
    responses=_ERRORS,
    summary="Upload one or more documents for processing",
)
async def upload_documents(
    files: Annotated[
        list[UploadFile],
        File(description="PDF, JPG, PNG, TIFF, XLSX, XLS or CSV. Type is checked by content."),
    ],
    db: DbSession,
    storage: StorageDep,
    queue: QueueDep,
    settings: SettingsDep,
    user: Reviewer,
) -> UploadResponse:
    """Accepts the valid files (status `queued`, sent to the workers) and lists the rejected
    ones with a reason.

    Returns 202 if at least one file was accepted; an error if none was.
    """
    result = await documents_service.create_documents(
        db,
        storage,
        queue,
        [documents_service.IncomingFile(f.filename, f.file) for f in files],
        max_files=settings.max_files_per_upload,
        max_file_bytes=settings.max_upload_bytes,
        user_id=user.id,
    )
    return UploadResponse.from_result(result)


# --- reading -----------------------------------------------------------------------------


def _out(row: document_views.DocumentRow) -> DocumentOut:
    return DocumentOut.model_validate(row.document).model_copy(
        update={"invoice_count": row.invoice_count, "needs_review_count": row.needs_review_count}
    )


@router.get("", response_model=Page[DocumentOut], summary="List documents")
async def list_documents(
    db: DbSession,
    _: CurrentUser,
    page: Annotated[Pagination, Depends(pagination)],
    status: Annotated[list[DocumentStatus], Query()] = [],  # noqa: B006 (FastAPI reads it)
    file_type: Annotated[list[FileType], Query()] = [],  # noqa: B006
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    needs_review: bool | None = None,
    q: Annotated[str | None, Query(max_length=200, description="In the file name")] = None,
    batch_id: uuid.UUID | None = None,
) -> Page[DocumentOut]:
    """Newest first. `status` and `file_type` can be repeated (?status=failed&status=queued)."""
    filters = document_views.DocumentFilters(
        status=status,
        file_type=file_type,
        created_from=created_from,
        created_to=created_to,
        needs_review=needs_review,
        q=q,
        batch_id=batch_id,
    )
    rows, total = await document_views.list_documents(db, filters, page.limit, page.offset)
    return Page(items=[_out(r) for r in rows], total=total, limit=page.limit, offset=page.offset)


@router.get("/{document_id}", response_model=DocumentOut, summary="Document status and progress")
async def get_document(document_id: uuid.UUID, db: DbSession, _: CurrentUser) -> DocumentOut:
    return _out(await document_views.get_document(db, document_id))


@router.get(
    "/{document_id}/events",
    response_model=list[EventOut],
    summary="Processing history (use /events/stream for live progress)",
)
async def document_events(
    document_id: uuid.UUID,
    db: DbSession,
    _: CurrentUser,
    after_id: Annotated[int | None, Query(description="Only events after this id")] = None,
) -> list[EventOut]:
    events = await document_views.events(db, document_id, after_id)
    return [EventOut.model_validate(e) for e in events]


@router.get(
    "/{document_id}/events/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
    summary="Live progress (Server-Sent Events)",
)
async def document_event_stream(
    document_id: uuid.UUID,
    db: DbSession,
    _: CurrentUser,
    last_event_id: Annotated[int | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    """Events `processing` (one per processing event), `status` (status/progress changed)
    and `done` (finished: completed, needs_review or failed). Send the bearer token in the
    Authorization header (read the stream with fetch, not EventSource)."""
    await document_views.get_document(db, document_id)  # 404 before the stream starts
    return StreamingResponse(
        document_views.stream_progress(db, document_id, last_event_id=last_event_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get(
    "/{document_id}/results",
    response_model=DocumentResults,
    summary="Invoices, line items and validation issues",
)
async def document_results(
    document_id: uuid.UUID, db: DbSession, _: CurrentUser
) -> DocumentResults:
    invoices = await review.document_invoices(db, document_id)
    return DocumentResults(
        document_id=document_id, invoices=[InvoiceOut.model_validate(i) for i in invoices]
    )


@router.get("/{document_id}/pages/{page_no}", response_model=PageOut, summary="Page text")
async def document_page(
    document_id: uuid.UUID,
    page_no: Annotated[int, Path(ge=1)],
    db: DbSession,
    _: CurrentUser,
) -> PageOut:
    page, has_image = await document_views.get_page(db, document_id, page_no)
    return PageOut.model_validate(page).model_copy(update={"has_image": has_image})


@router.get(
    "/{document_id}/pages/{page_no}/image",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}},
    summary="Page preview image (PNG)",
)
async def document_page_image(
    document_id: uuid.UUID,
    page_no: Annotated[int, Path(ge=1)],
    db: DbSession,
    storage: StorageDep,
    _: CurrentUser,
) -> Response:
    png = await document_views.page_image(db, storage, document_id, page_no)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


# --- reprocessing --------------------------------------------------------------------------


@router.post(
    "/{document_id}/reprocess",
    status_code=202,
    response_model=DocumentOut,
    summary="Process a document again",
)
async def reprocess_document(
    document_id: uuid.UUID,
    db: DbSession,
    queue: QueueDep,
    user: Reviewer,
    body: ReprocessRequest | None = None,
) -> DocumentOut:
    """409 while it is still processing, or when its invoices have manual corrections
    (send `force: true` to discard them)."""
    body = body or ReprocessRequest()
    await document_views.reprocess(
        db, queue, document_id, from_stage=body.from_stage, force=body.force, user=user
    )
    return _out(await document_views.get_document(db, document_id))


# --- deletion ------------------------------------------------------------------------------


@router.delete(
    "/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "NOT_FOUND: document does not exist",
        }
    },
    summary="Delete a document",
)
async def delete_document(
    document_id: uuid.UUID,
    db: DbSession,
    storage: StorageDep,
    user: Reviewer,
) -> Response:
    """Permanently deletes the document, its stored file, pages, extracted invoices,
    processing history, and related cross-verifications."""
    await document_views.delete_document(db, storage, document_id, user=user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
