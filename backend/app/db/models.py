"""SQLAlchemy models. Spec: DESIGN.md §2.

Money is NUMERIC(18,4) (`Decimal`), never float. Line-item quantities and unit prices get six
decimals (NUMERIC(20,6)): unit prices like 0.00125 are real. Values that don't fit are not
stored rounded; the pipeline nulls them with an issue (services/invoices.py).

Not built (yet): `processing_jobs` (and `processing_events.job_id`): the events timeline
already records every run, including reprocessing.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    Computed,
    Date,
    ForeignKey,
    Index,
    Numeric,
    Text,
    UniqueConstraint,
)
from sqlalchemy import text as sql_text  # aliased: `Page.text` is a column name
from sqlalchemy.dialects.postgresql import CITEXT, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from app.db.base import Base, CreatedAtMixin, TimestampMixin, UUIDPkMixin, pg_enum
from app.db.enums import (
    CrossVerificationKind,
    CrossVerificationStatus,
    DocumentKind,
    DocumentStatus,
    EventLevel,
    ExtractionMethod,
    FileType,
    InvoiceStatus,
    IssueSeverity,
    MatchMethod,
    MatchOutcome,
    PageMethod,
    UserRole,
)

EMBEDDING_DIM = 384  # all-MiniLM-L6-v2 (search/embeddings.py)
MONEY = Numeric(18, 4)
FINE_NUMBER = Numeric(20, 6)  # line-item quantity and unit price
CONFIDENCE = Numeric(5, 4)  # 0-1


class User(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(CITEXT, unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[UserRole] = mapped_column(
        pg_enum(UserRole, "user_role"),
        default=UserRole.VIEWER,
        server_default=UserRole.VIEWER.value,
    )
    is_active: Mapped[bool] = mapped_column(default=True, server_default=sql_text("true"))


class UploadBatch(UUIDPkMixin, CreatedAtMixin, Base):
    """One POST /documents request."""

    __tablename__ = "upload_batches"

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    file_count: Mapped[int] = mapped_column(default=0, server_default=sql_text("0"))


class Document(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "documents"

    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("upload_batches.id", ondelete="SET NULL"), index=True
    )

    original_filename: Mapped[str] = mapped_column(Text)  # display only, sanitized
    storage_key: Mapped[str] = mapped_column(Text, unique=True)  # uuid path, never user filename
    sha256: Mapped[str] = mapped_column(CHAR(64), index=True)
    mime_type: Mapped[str] = mapped_column(Text)  # from magic bytes, not the extension
    file_type: Mapped[FileType] = mapped_column(pg_enum(FileType, "file_type"))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    page_count: Mapped[int | None]  # pages, frames or sheets; unknown until ingested
    pages_done: Mapped[int] = mapped_column(default=0, server_default=sql_text("0"))
    # Times a worker started on this document. Guards against a file that kills the worker
    # process every time (redelivered forever with acks_late); reset by reprocessing.
    processing_attempts: Mapped[int] = mapped_column(default=0, server_default=sql_text("0"))
    status: Mapped[DocumentStatus] = mapped_column(
        pg_enum(DocumentStatus, "document_status"),
        default=DocumentStatus.QUEUED,
        server_default=DocumentStatus.QUEUED.value,
        index=True,
    )
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None]

    pages: Mapped[list["Page"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Page.page_no",
    )
    events: Mapped[list["ProcessingEvent"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ProcessingEvent.id",
    )
    invoices: Mapped[list["Invoice"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Invoice.seq",
    )

    __table_args__ = (
        CheckConstraint("size_bytes >= 0", name="size_bytes_non_negative"),
        CheckConstraint("page_count IS NULL OR page_count >= 0", name="page_count_non_negative"),
        CheckConstraint("pages_done >= 0", name="pages_done_non_negative"),
        CheckConstraint("processing_attempts >= 0", name="processing_attempts_non_negative"),
    )


class Page(UUIDPkMixin, CreatedAtMixin, Base):
    """One PDF page, image frame, or spreadsheet sheet. `page_no` is 1-based."""

    __tablename__ = "pages"

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    page_no: Mapped[int]
    sheet_name: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text, default="", server_default="")
    method: Mapped[PageMethod] = mapped_column(pg_enum(PageMethod, "page_method"))
    ocr_confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))  # 0-100
    preprocess: Mapped[dict[str, Any] | None]  # OCR reason, deskew angle, dpi... (NULL if none)
    # Full-text search vector, maintained by Postgres. Deferred: never loaded unless asked.
    tsv: Mapped[str | None] = deferred(
        mapped_column(
            TSVECTOR, Computed("to_tsvector('english', coalesce(text, ''))", persisted=True)
        )
    )

    document: Mapped[Document] = relationship(back_populates="pages")

    __table_args__ = (
        # NULLS NOT DISTINCT: PDF pages have sheet_name NULL and must still be unique,
        # otherwise a retried task could insert the same page twice (rule 7: idempotent).
        UniqueConstraint(
            "document_id", "page_no", "sheet_name", postgresql_nulls_not_distinct=True
        ),
        Index("ix_pages_tsv", "tsv", postgresql_using="gin"),
        CheckConstraint("page_no >= 1", name="page_no_positive"),
        CheckConstraint(
            "ocr_confidence IS NULL OR ocr_confidence BETWEEN 0 AND 100",
            name="ocr_confidence_range",
        ),
    )


class ProcessingEvent(CreatedAtMixin, Base):
    """Append-only timeline of what happened to a document. Messages: IDs/counts only."""

    __tablename__ = "processing_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)  # bigserial
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    stage: Mapped[str] = mapped_column(Text)
    level: Mapped[EventLevel] = mapped_column(
        pg_enum(EventLevel, "event_level"),
        default=EventLevel.INFO,
        server_default=EventLevel.INFO.value,
    )
    message: Mapped[str] = mapped_column(Text)
    # timings, page ranges, token usage
    meta: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=sql_text("'{}'::jsonb")
    )

    document: Mapped[Document] = relationship(back_populates="events")

    __table_args__ = (
        Index("ix_processing_events_document_id_created_at", "document_id", "created_at"),
    )


class Invoice(UUIDPkMixin, TimestampMixin, Base):
    """One invoice found in a document (a PDF segment or a spreadsheet row group)."""

    __tablename__ = "invoices"

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    seq: Mapped[int]  # 1-based order within the document; with document_id, the stable key
    page_start: Mapped[int | None]
    page_end: Mapped[int | None]
    source_sheet: Mapped[str | None] = mapped_column(Text)
    source_row: Mapped[int | None]

    invoice_number: Mapped[str | None] = mapped_column(Text)  # as extracted
    invoice_number_norm: Mapped[str | None] = mapped_column(Text)
    invoice_date: Mapped[date | None] = mapped_column(Date)
    supplier_name: Mapped[str | None] = mapped_column(Text)
    supplier_norm: Mapped[str | None] = mapped_column(Text)
    customer_name: Mapped[str | None] = mapped_column(Text)
    subtotal: Mapped[Decimal | None] = mapped_column(MONEY)
    tax: Mapped[Decimal | None] = mapped_column(MONEY)
    discount: Mapped[Decimal | None] = mapped_column(MONEY)
    shipping: Mapped[Decimal | None] = mapped_column(MONEY)
    total: Mapped[Decimal | None] = mapped_column(MONEY)
    currency: Mapped[str | None] = mapped_column(CHAR(3))  # ISO-4217

    # Values as printed (after the evidence check), the per-field confidence and evidence
    # {page, quote, start, end}: what the reviewer compares the typed columns with.
    raw_values: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=sql_text("'{}'::jsonb")
    )
    field_confidence: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=sql_text("'{}'::jsonb")
    )
    evidence: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=sql_text("'{}'::jsonb")
    )
    extraction_method: Mapped[ExtractionMethod] = mapped_column(
        pg_enum(ExtractionMethod, "extraction_method")
    )
    document_kind: Mapped[DocumentKind] = mapped_column(
        pg_enum(DocumentKind, "document_kind"),
        default=DocumentKind.INVOICE,
        server_default=DocumentKind.INVOICE.value,
    )
    model_name: Mapped[str | None] = mapped_column(Text)
    prompt_version: Mapped[str | None] = mapped_column(Text)
    raw_output: Mapped[dict[str, Any] | None]  # the LLM reply as received (audit)
    warnings: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=sql_text("'[]'::jsonb")
    )

    status: Mapped[InvoiceStatus] = mapped_column(
        pg_enum(InvoiceStatus, "invoice_status"),
        default=InvoiceStatus.OK,
        server_default=InvoiceStatus.OK.value,
        index=True,
    )
    version: Mapped[int] = mapped_column(default=1, server_default=sql_text("1"))
    search_tsv: Mapped[str | None] = deferred(
        mapped_column(
            TSVECTOR,
            Computed(
                "to_tsvector('simple', coalesce(invoice_number, '') || ' ' || "
                "coalesce(supplier_name, '') || ' ' || coalesce(customer_name, ''))",
                persisted=True,
            ),
        )
    )

    document: Mapped[Document] = relationship(back_populates="invoices")
    line_items: Mapped[list["LineItem"]] = relationship(
        back_populates="invoice",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="LineItem.line_no",
    )
    issues: Mapped[list["ValidationIssue"]] = relationship(
        back_populates="invoice",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ValidationIssue.created_at",
    )

    __table_args__ = (
        UniqueConstraint("document_id", "seq"),
        Index("ix_invoices_document_id", "document_id"),
        Index("ix_invoices_duplicate_key", "supplier_norm", "invoice_number_norm"),
        Index("ix_invoices_invoice_date", "invoice_date"),
        Index("ix_invoices_total", "total"),
        Index("ix_invoices_search_tsv", "search_tsv", postgresql_using="gin"),
        Index(
            "ix_invoices_supplier_norm_trgm",
            "supplier_norm",
            postgresql_using="gin",
            postgresql_ops={"supplier_norm": "gin_trgm_ops"},
        ),
        Index(
            "ix_invoices_invoice_number_norm_trgm",
            "invoice_number_norm",
            postgresql_using="gin",
            postgresql_ops={"invoice_number_norm": "gin_trgm_ops"},
        ),
        CheckConstraint("seq >= 1", name="seq_positive"),
        CheckConstraint("version >= 1", name="version_positive"),
    )


class LineItem(UUIDPkMixin, Base):
    __tablename__ = "line_items"

    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"))
    line_no: Mapped[int]  # 1-based
    description: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[Decimal | None] = mapped_column(FINE_NUMBER)
    unit_price: Mapped[Decimal | None] = mapped_column(FINE_NUMBER)
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    raw_values: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=sql_text("'{}'::jsonb")
    )
    confidence: Mapped[Decimal | None] = mapped_column(CONFIDENCE)
    evidence: Mapped[dict[str, Any] | None]

    invoice: Mapped[Invoice] = relationship(back_populates="line_items")

    __table_args__ = (
        UniqueConstraint("invoice_id", "line_no"),
        CheckConstraint("line_no >= 1", name="line_no_positive"),
    )


class ValidationIssue(UUIDPkMixin, CreatedAtMixin, Base):
    __tablename__ = "validation_issues"

    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), index=True
    )
    rule_code: Mapped[str] = mapped_column(Text, index=True)  # validate/codes.py RuleCode
    severity: Mapped[IssueSeverity] = mapped_column(pg_enum(IssueSeverity, "issue_severity"))
    field: Mapped[str | None] = mapped_column(Text)  # "total", "line_items[2].amount"
    message: Mapped[str] = mapped_column(Text)
    expected: Mapped[str | None] = mapped_column(Text)  # computed values live here only
    actual: Mapped[str | None] = mapped_column(Text)
    # candidates, related invoice ids...
    details: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=sql_text("'{}'::jsonb")
    )
    resolved: Mapped[bool] = mapped_column(default=False, server_default=sql_text("false"))
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    resolved_at: Mapped[datetime | None]

    invoice: Mapped[Invoice] = relationship(back_populates="issues")


class Correction(UUIDPkMixin, CreatedAtMixin, Base):
    """Audit trail of manual corrections. Append-only: never updated or deleted."""

    __tablename__ = "corrections"

    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), index=True
    )
    field_path: Mapped[str] = mapped_column(Text)  # "total", "line_items[2].amount"
    old_value: Mapped[Any] = mapped_column(JSONB)
    new_value: Mapped[Any] = mapped_column(JSONB)
    reason: Mapped[str | None] = mapped_column(Text)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    invoice_version: Mapped[int]  # the invoice version this correction produced


class CrossVerification(UUIDPkMixin, CreatedAtMixin, Base):
    __tablename__ = "cross_verifications"

    left_document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    right_document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[CrossVerificationKind] = mapped_column(
        pg_enum(CrossVerificationKind, "cross_verification_kind")
    )
    status: Mapped[CrossVerificationStatus] = mapped_column(
        pg_enum(CrossVerificationStatus, "cross_verification_status"),
        default=CrossVerificationStatus.PENDING,
        server_default=CrossVerificationStatus.PENDING.value,
    )
    summary: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=sql_text("'{}'::jsonb")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    completed_at: Mapped[datetime | None]

    results: Mapped[list["CrossVerificationResult"]] = relationship(
        back_populates="cross_verification",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="CrossVerificationResult.position",
    )


class CrossVerificationResult(UUIDPkMixin, Base):
    __tablename__ = "cross_verification_results"

    cross_verification_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cross_verifications.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int]  # display order
    left_invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("invoices.id", ondelete="SET NULL")
    )
    right_invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("invoices.id", ondelete="SET NULL")
    )
    match_method: Mapped[MatchMethod | None] = mapped_column(pg_enum(MatchMethod, "match_method"))
    outcome: Mapped[MatchOutcome] = mapped_column(pg_enum(MatchOutcome, "match_outcome"))
    # [{field, left, right, delta}]: money as strings
    diffs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=sql_text("'[]'::jsonb")
    )

    cross_verification: Mapped[CrossVerification] = relationship(back_populates="results")


class Chunk(UUIDPkMixin, CreatedAtMixin, Base):
    """A piece of page text with its embedding, for semantic search."""

    __tablename__ = "chunks"

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    page_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("invoices.id", ondelete="SET NULL")
    )
    page_no: Mapped[int | None]
    chunk_no: Mapped[int]  # order within the page
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))

    __table_args__ = (
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )
