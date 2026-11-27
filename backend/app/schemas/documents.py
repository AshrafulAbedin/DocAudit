import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.db.enums import DocumentStatus, FileType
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
    documents: list[UploadedDocument]
    rejected: list[RejectedUpload]

    @classmethod
    def from_result(cls, result: UploadResult) -> "UploadResponse":
        return cls(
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
