import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.db.enums import DocumentStatus, EventLevel, FileType, PageMethod
from app.schemas.common import Number
from app.services.documents import UploadResult


class UploadedDocument(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    original_filename: str
    file_type: FileType
    mime_type: str
    size_bytes: int
    sha256: str
    status: DocumentStatus
    created_at: datetime
    duplicate_of: uuid.UUID | None = None


class RejectedUpload(BaseModel):
    filename: str
    code: str
    message: str


class UploadResponse(BaseModel):
    batch_id: uuid.UUID | None
    documents: list[UploadedDocument]
    rejected: list[RejectedUpload]

    @classmethod
    def from_result(cls, result: UploadResult) -> "UploadResponse":
        return cls(
            batch_id=result.batch_id,
            documents=[
                UploadedDocument.model_validate(item.document).model_copy(
                    update={"duplicate_of": item.duplicate_of}
                )
                for item in result.accepted
            ],
            rejected=[
                RejectedUpload(filename=r.filename, code=r.code, message=r.message)
                for r in result.rejected
            ],
        )


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    batch_id: uuid.UUID | None
    original_filename: str
    file_type: FileType
    mime_type: str
    size_bytes: int
    sha256: str
    status: DocumentStatus
    error_code: str | None
    error_message: str | None
    page_count: int | None
    pages_done: int
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    invoice_count: int = 0
    needs_review_count: int = 0  # invoices of this document waiting for review

    @computed_field  # type: ignore[prop-decorator]
    @property
    def progress(self) -> float:
        """0-100: pages read so far (extraction counts as the last step)."""
        if self.status in {DocumentStatus.COMPLETED, DocumentStatus.NEEDS_REVIEW}:
            return 100.0
        if not self.page_count:
            return 0.0
        return round(min(self.pages_done / self.page_count, 1.0) * 95, 1)


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    stage: str
    level: EventLevel
    message: str
    meta: dict[str, Any]
    created_at: datetime


class PageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    page_no: int
    sheet_name: str | None
    method: PageMethod
    text: str
    ocr_confidence: Number | None
    preprocess: dict[str, Any] | None
    has_image: bool = False  # GET .../image renders it (PDF pages and images only)


class ReprocessRequest(BaseModel):
    from_stage: Literal["ingest", "extract"] = Field(
        default="ingest",
        description="ingest: read the file again (text layer / OCR); extract: keep the pages, "
        "run extraction and validation again",
    )
    force: bool = Field(
        default=False, description="Also when invoices have manual corrections (they are lost)"
    )


class ReprocessFailedRequest(BaseModel):
    error_code: str | None = Field(default=None, description="Only documents failed with this code")


class ReprocessResult(BaseModel):
    document_ids: list[uuid.UUID]
