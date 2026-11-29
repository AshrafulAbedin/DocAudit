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


class UserRole(StrEnum):
    """viewer: read only. reviewer: + correct invoices, resolve issues, reprocess.
    admin: + manage users."""

    ADMIN = "admin"
    REVIEWER = "reviewer"
    VIEWER = "viewer"


class InvoiceStatus(StrEnum):
    OK = "ok"
    NEEDS_REVIEW = "needs_review"
    REVIEWED = "reviewed"  # a person checked it (corrected or confirmed)
    REJECTED = "rejected"


class DocumentKind(StrEnum):
    """What an extracted record is. A delivery challan lists goods sent, without prices:
    no total or currency is expected (validate/rules.py)."""

    INVOICE = "invoice"
    DELIVERY_CHALLAN = "delivery_challan"


class ExtractionMethod(StrEnum):
    LLM = "llm"
    RULES = "rules"
    SPREADSHEET = "spreadsheet"
    MANUAL = "manual"


class IssueSeverity(StrEnum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class CrossVerificationKind(StrEnum):
    """ "pdf" = any page document (PDF, scan, photo); "excel" = any spreadsheet (XLSX, XLS,
    CSV). Names as in DESIGN.md."""

    PDF_PDF = "pdf_pdf"
    PDF_EXCEL = "pdf_excel"
    EXCEL_EXCEL = "excel_excel"


class CrossVerificationStatus(StrEnum):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"


class MatchMethod(StrEnum):
    EXACT_KEY = "exact_key"  # same supplier + invoice number
    FUZZY = "fuzzy"  # similar number/supplier, or same supplier + total + date


class MatchOutcome(StrEnum):
    MATCHED = "matched"
    MISMATCHED = "mismatched"
    MISSING_LEFT = "missing_left"  # only in the right document
    MISSING_RIGHT = "missing_right"  # only in the left document
