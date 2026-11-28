"""Bulk jobs, cross-verifications, search and dashboard counters."""

import uuid
from http import HTTPStatus
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, DbSession, QueueDep, Reviewer
from app.core.errors import AppError, ErrorCode
from app.db.models import CrossVerification, CrossVerificationResult, Invoice
from app.schemas.crossverify import (
    CrossVerificationOut,
    CrossVerificationRequest,
    CrossVerificationResultOut,
)
from app.schemas.documents import ReprocessFailedRequest, ReprocessResult
from app.schemas.invoices import InvoiceSummary
from app.schemas.search import SearchHit, SearchResponse
from app.services import crossverify, document_views
from app.services import search as search_service
from app.services.stats import stats

router = APIRouter()


@router.post(
    "/jobs/reprocess-failed",
    status_code=202,
    response_model=ReprocessResult,
    tags=["documents"],
    summary="Retry failed documents (at most 500 per call)",
)
async def reprocess_failed(
    db: DbSession, queue: QueueDep, user: Reviewer, body: ReprocessFailedRequest | None = None
) -> ReprocessResult:
    ids = await document_views.reprocess_failed(
        db, queue, error_code=body.error_code if body else None, user=user
    )
    return ReprocessResult(document_ids=ids)


@router.post(
    "/cross-verifications",
    status_code=202,
    response_model=CrossVerificationOut,
    tags=["cross-verification"],
    summary="Compare the invoices of two documents",
)
async def create_cross_verification(
    body: CrossVerificationRequest, db: DbSession, queue: QueueDep, user: Reviewer
) -> CrossVerificationOut:
    """Runs in the background: poll GET /cross-verifications/{id} until `completed`."""
    cv = await crossverify.create(db, queue, body.left_document_id, body.right_document_id, user.id)
    return _cv_out(cv, [])


@router.get(
    "/cross-verifications/{cv_id}",
    response_model=CrossVerificationOut,
    tags=["cross-verification"],
    summary="Matched and mismatched invoices with field differences",
)
async def get_cross_verification(
    cv_id: uuid.UUID, db: DbSession, _: CurrentUser
) -> CrossVerificationOut:
    cv = await db.scalar(
        select(CrossVerification)
        .where(CrossVerification.id == cv_id)
        .options(selectinload(CrossVerification.results))
    )
    if cv is None:
        raise AppError(
            ErrorCode.NOT_FOUND, "Cross-verification not found", status_code=HTTPStatus.NOT_FOUND
        )
    invoice_ids = {
        i for r in cv.results for i in (r.left_invoice_id, r.right_invoice_id) if i is not None
    }
    invoices = {
        inv.id: InvoiceSummary.model_validate(inv)
        for inv in await db.scalars(select(Invoice).where(Invoice.id.in_(invoice_ids)))
    }
    return _cv_out(cv, [_result(r, invoices) for r in cv.results])


def _cv_out(
    cv: CrossVerification, results: list[CrossVerificationResultOut]
) -> CrossVerificationOut:
    # Built field by field: validating the ORM object would lazy-load `results` (not
    # possible on an async session) and those rows aren't in the response shape anyway.
    return CrossVerificationOut(
        id=cv.id,
        left_document_id=cv.left_document_id,
        right_document_id=cv.right_document_id,
        kind=cv.kind,
        status=cv.status,
        summary=cv.summary,
        created_by=cv.created_by,
        created_at=cv.created_at,
        completed_at=cv.completed_at,
        results=results,
    )


def _result(
    r: CrossVerificationResult, invoices: dict[uuid.UUID, InvoiceSummary]
) -> CrossVerificationResultOut:
    return CrossVerificationResultOut(
        position=r.position,
        outcome=r.outcome,
        match_method=r.match_method,
        left_invoice=invoices.get(r.left_invoice_id) if r.left_invoice_id else None,
        right_invoice=invoices.get(r.right_invoice_id) if r.right_invoice_id else None,
        diffs=r.diffs,
    )


@router.get("/stats", tags=["dashboard"], summary="Dashboard counters")
async def get_stats(db: DbSession, _: CurrentUser) -> dict[str, Any]:
    return await stats(db)


@router.get(
    "/search",
    response_model=SearchResponse,
    tags=["search"],
    summary="Search document text (keyword, semantic or hybrid)",
)
async def search(
    request: Request,
    db: DbSession,
    _: CurrentUser,
    q: Annotated[str, Query(min_length=2, max_length=300)],
    mode: Literal["keyword", "semantic", "hybrid"] = "hybrid",
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> SearchResponse:
    """keyword: words and phrases (`"total due"`, `-draft`, `or`). semantic: by meaning
    ("office paper" finds "A4 Paper (box)"). hybrid: both, fused by rank."""
    result = await search_service.search(db, q, mode, limit, request.app.state.embedder)
    return SearchResponse(
        query=q,
        mode=result.mode,
        semantic_available=result.semantic_available,
        hits=[
            SearchHit(
                document_id=h.document_id,
                original_filename=h.original_filename,
                page_no=h.page_no,
                invoice_id=h.invoice_id,
                score=h.score,
                snippet=h.snippet,
                highlights=h.highlights,
                sources=h.sources,  # type: ignore[arg-type]
            )
            for h in result.hits
        ],
    )
