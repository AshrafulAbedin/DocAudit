"""SQLAlchemy models. Spec: DESIGN.md §2.

Tables so far: documents, pages, processing_events (BUILD_GUIDE Step 5).
Deferred until their target tables exist, each added in that table's migration:
  - documents.batch_id        -> upload_batches.id
  - processing_events.job_id  -> processing_jobs.id
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    Numeric,
    Text,
    UniqueConstraint,
)
from sqlalchemy import text as sql_text  # aliased: `Page.text` is a column name
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from app.db.base import Base, CreatedAtMixin, TimestampMixin, UUIDPkMixin, pg_enum
from app.db.enums import DocumentStatus, EventLevel, FileType, PageMethod


class Document(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "documents"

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
