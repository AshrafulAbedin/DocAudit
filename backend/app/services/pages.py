"""Saving ingested pages.

Idempotent by delete-then-insert (rule 7): `reset_pages` wipes a document's pages before a
run, so a retried or re-delivered task rebuilds them instead of duplicating rows (the unique
constraint on (document_id, page_no, sheet_name) backs this up).

Pages are written in batches, each in its own short transaction, so `pages_done` shows
progress on a 1000-page PDF and no transaction holds 1000 pages of text. A page that still
needs OCR is stored right away but only counts as done once OCR has replaced it.
"""

import uuid
from collections.abc import Sequence

from sqlalchemy import delete, update
from sqlalchemy.orm import Session

from app.db.models import Document, Page
from app.pipeline.ingest.result import PageResult

PAGE_BATCH_SIZE = 50


def reset_pages(session: Session, document_id: uuid.UUID, page_count: int) -> None:
    session.execute(delete(Page).where(Page.document_id == document_id))
    session.execute(
        update(Document)
        .where(Document.id == document_id)
        .values(page_count=page_count, pages_done=0)
    )


def add_pages(session: Session, document_id: uuid.UUID, results: Sequence[PageResult]) -> None:
    session.add_all(
        Page(
            document_id=document_id,
            page_no=result.page_no,
            sheet_name=result.sheet_name,
            text=result.text,
            method=result.method,
            ocr_confidence=result.confidence,
            preprocess=dict(result.preprocess) or None,
        )
        for result in results
    )
    _count_done(session, document_id, sum(not result.needs_ocr for result in results))


def replace_page(session: Session, document_id: uuid.UUID, result: PageResult) -> None:
    """Overwrite a stored page with its final version (after OCR) and count it as done."""
    session.execute(
        update(Page)
        .where(
            Page.document_id == document_id,
            Page.page_no == result.page_no,
            Page.sheet_name.is_(None)
            if result.sheet_name is None
            else Page.sheet_name == result.sheet_name,
        )
        .values(
            text=result.text,
            method=result.method,
            ocr_confidence=result.confidence,
            preprocess=dict(result.preprocess) or None,
        )
    )
    _count_done(session, document_id, 1)


def _count_done(session: Session, document_id: uuid.UUID, count: int) -> None:
    if count:
        session.execute(
            update(Document)
            .where(Document.id == document_id)
            .values(pages_done=Document.pages_done + count)
        )
