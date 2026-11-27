from typing import Annotated, Any

from fastapi import APIRouter, File, UploadFile, status

from app.api.deps import DbSession, QueueDep, SettingsDep, StorageDep
from app.schemas.documents import UploadResponse
from app.schemas.errors import ErrorResponse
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
    )
    return UploadResponse.from_result(result)
