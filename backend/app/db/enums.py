"""Enums shared by the DB models and the API schemas.

Stored in Postgres as native enum types using the lowercase *values*.
Adding a value later needs a migration with `ALTER TYPE ... ADD VALUE` (autogenerate
does not detect enum changes).
"""

from enum import StrEnum


class FileType(StrEnum):
    PDF = "pdf"
    IMAGE = "image"  # JPG / PNG
    TIFF = "tiff"  # separate: may be multi-frame
    XLSX = "xlsx"
    XLS = "xls"
    CSV = "csv"


class DocumentStatus(StrEnum):
    """See the state machine in DESIGN.md §1."""

    QUEUED = "queued"
    INGESTING = "ingesting"
    OCR = "ocr"
    EXTRACTING = "extracting"
    VALIDATING = "validating"
    COMPLETED = "completed"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"


class PageMethod(StrEnum):
    TEXT_LAYER = "text_layer"
    OCR = "ocr"
    SPREADSHEET = "spreadsheet"


class EventLevel(StrEnum):
    INFO = "info"
    WARN = "warn"
    ERROR = "error"


class DocumentErrorCode(StrEnum):
    """Why a document ended as `failed` (stored in documents.error_code, a text column)."""

    CORRUPTED_FILE = "CORRUPTED_FILE"
    ENCRYPTED_PDF = "ENCRYPTED_PDF"
    UNSUPPORTED_TYPE = "UNSUPPORTED_TYPE"
    FILE_MISSING = "FILE_MISSING"  # stored file gone (storage problem, not the user's file)
    IMAGE_TOO_LARGE = "IMAGE_TOO_LARGE"  # pixel/frame limits (decompression-bomb guard)
    SPREADSHEET_TOO_LARGE = "SPREADSHEET_TOO_LARGE"  # cell/sheet limits, zip-bomb guard
    ENCRYPTED_FILE = "ENCRYPTED_FILE"  # password-protected workbook
    PROCESSING_INTERRUPTED = "PROCESSING_INTERRUPTED"  # worker died on it too many times
    OCR_FAILED = "OCR_FAILED"
    LLM_FAILED = "LLM_FAILED"
    TIMEOUT = "TIMEOUT"
    INTERNAL_ERROR = "INTERNAL_ERROR"  # unexpected bug; details only in the worker log
