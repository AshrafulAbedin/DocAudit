"""Dashboard counters (GET /stats). Aggregates only: no document content."""

from typing import Any

from sqlalchemy import Float, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import DocumentStatus
from app.db.models import CrossVerification, Document, Invoice, ProcessingEvent, ValidationIssue

FINISHED = (DocumentStatus.COMPLETED, DocumentStatus.NEEDS_REVIEW)


async def stats(db: AsyncSession) -> dict[str, Any]:
    documents = {
        status.value: count
        for status, count in await db.execute(
            select(Document.status, func.count()).group_by(Document.status)
        )
    }
    invoices = {
        status.value: count
        for status, count in await db.execute(
            select(Invoice.status, func.count()).group_by(Invoice.status)
        )
    }
    issues = {
        code: count
        for code, count in await db.execute(
            select(ValidationIssue.rule_code, func.count())
            .where(ValidationIssue.resolved.is_(False))
            .group_by(ValidationIssue.rule_code)
            .order_by(func.count().desc())
        )
    }
    duration = cast(ProcessingEvent.meta["duration_ms"].astext, Float)
    timing = (
        await db.execute(
            select(
                func.avg(duration),
                func.percentile_cont(0.5).within_group(duration),
                func.percentile_cont(0.95).within_group(duration),
            ).where(
                ProcessingEvent.stage == "pipeline",
                ProcessingEvent.message == "processing completed",
            )
        )
    ).one()
    tokens = cast(ProcessingEvent.meta["input_tokens"].astext, Float) + cast(
        ProcessingEvent.meta["output_tokens"].astext, Float
    )
    llm_tokens = await db.scalar(
        select(func.coalesce(func.sum(tokens), 0)).where(
            ProcessingEvent.message == "extraction finished"
        )
    )
    finished = sum(documents.get(s.value, 0) for s in FINISHED)
    failed = documents.get(DocumentStatus.FAILED.value, 0)
    return {
        "documents": {"total": sum(documents.values()), "by_status": documents},
        "invoices": {"total": sum(invoices.values()), "by_status": invoices},
        "open_issues_by_rule": issues,
        "success_rate": round(finished / (finished + failed), 4) if finished + failed else None,
        "processing_ms": {
            "avg": _round(timing[0]),
            "p50": _round(timing[1]),
            "p95": _round(timing[2]),
        },
        "llm_tokens": int(llm_tokens or 0),
        "cross_verifications": await db.scalar(select(func.count()).select_from(CrossVerification)),
    }


def _round(value: float | None) -> float | None:
    return None if value is None else round(float(value), 1)
