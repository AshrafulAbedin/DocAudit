"""Known ways a document can fail ingestion.

Each error carries the `error_code` stored on the document and a message that is shown to
users, so the message must never contain document text or internal details (rule 8).
"""

import logging
from typing import ClassVar

from app.db.enums import DocumentErrorCode


class IngestError(Exception):
    code: ClassVar[DocumentErrorCode] = DocumentErrorCode.INTERNAL_ERROR
    default_message: ClassVar[str] = "The document could not be processed"
    # A bad file is an expected outcome, not a system fault: logged as WARNING (see
    # `log_stage`), so alerts on ERROR only fire for real problems.
    log_level: ClassVar[int] = logging.WARNING

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.default_message)

    @property
    def message(self) -> str:
        return str(self)


class CorruptedFileError(IngestError):
    code = DocumentErrorCode.CORRUPTED_FILE
    default_message = "The file is damaged and could not be read"


class EncryptedPdfError(IngestError):
    code = DocumentErrorCode.ENCRYPTED_PDF
    default_message = "The PDF is password-protected"


class EncryptedFileError(IngestError):
    code = DocumentErrorCode.ENCRYPTED_FILE
    default_message = "The file is password-protected"


class UnsupportedFileError(IngestError):
    """Passed the upload check but isn't what it looked like (e.g. a Word .doc shares the
    legacy .xls container format)."""

    code = DocumentErrorCode.UNSUPPORTED_TYPE
    default_message = "The file type is not supported"


class SpreadsheetTooLargeError(IngestError):
    code = DocumentErrorCode.SPREADSHEET_TOO_LARGE
    default_message = "The spreadsheet is too large to process"


class ImageTooLargeError(IngestError):
    """Too many pixels or frames: possibly a decompression bomb (a tiny file that expands
    to gigabytes in memory)."""

    code = DocumentErrorCode.IMAGE_TOO_LARGE
    default_message = "The image is too large to process"


class OcrFailedError(IngestError):
    code = DocumentErrorCode.OCR_FAILED
    default_message = "Text recognition (OCR) failed for every page"


class FileMissingError(IngestError):
    """The upload row exists but its stored file does not (storage lost or cleaned up)."""

    code = DocumentErrorCode.FILE_MISSING
    default_message = "The stored file for this document is missing"
