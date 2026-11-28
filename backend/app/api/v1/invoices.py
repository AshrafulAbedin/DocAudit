import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Response
from fastapi.responses import StreamingResponse

from app.api.deps import CurrentUser, DbSession, Reviewer
from app.db.enums import InvoiceStatus
from app.schemas.common import Page, Pagination, pagination
from app.schemas.invoices import (
    CorrectionOut,
    InvoiceOut,
    InvoicePatch,
    InvoiceSummary,
    IssueOut,
    ResolveRequest,
)
from app.services import review

router = APIRouter(tags=["invoices"])


def invoice_filters(
    supplier: Annotated[
        str | None, Query(max_length=200, description="Name, typos allowed")
    ] = None,
    number: Annotated[str | None, Query(max_length=100, description="Part of the number")] = None,
    q: Annotated[
        str | None, Query(max_length=200, description="Words in number/supplier/customer")
    ] = None,
    date_from: date | None = None,
    date_to: date | None = None,
    amount_min: Decimal | None = None,
    amount_max: Decimal | None = None,
    currency: Annotated[str | None, Query(min_length=3, max_length=3)] = None,
    status: Annotated[list[InvoiceStatus], Query()] = [],  # noqa: B006 (FastAPI reads it)
    document_id: uuid.UUID | None = None,
    rule_code: Annotated[str | None, Query(description="Has this open issue")] = None,
    sort: Annotated[
        str, Query(description="Field, - for descending: -invoice_date")
    ] = "-created_at",
) -> review.InvoiceFilters:
    return review.InvoiceFilters(
        supplier=supplier,
        number=number,
        q=q,
        date_from=date_from,
        date_to=date_to,
        amount_min=amount_min,
        amount_max=amount_max,
        currency=currency,
        status=status,
        document_id=document_id,
        rule_code=rule_code,
        sort=sort,
    )


Filters = Annotated[review.InvoiceFilters, Depends(invoice_filters)]


@router.get("/invoices", response_model=Page[InvoiceSummary], summary="Find invoices")
async def list_invoices(
    db: DbSession,
    _: CurrentUser,
    filters: Filters,
    page: Annotated[Pagination, Depends(pagination)],
) -> Page[InvoiceSummary]:
    invoices, total = await review.list_invoices(db, filters, page.limit, page.offset)
    return Page(
        items=[InvoiceSummary.model_validate(i) for i in invoices],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/invoices/{invoice_id}", response_model=InvoiceOut, summary="Invoice detail")
async def get_invoice(
    invoice_id: uuid.UUID, db: DbSession, _: CurrentUser, response: Response
) -> InvoiceOut:
    invoice = await review.get_invoice(db, invoice_id)
    response.headers["ETag"] = f'"{invoice.version}"'
    return InvoiceOut.model_validate(invoice)


@router.patch(
    "/invoices/{invoice_id}",
    response_model=InvoiceOut,
    summary="Correct an invoice (send its version in If-Match)",
)
async def correct_invoice(
    invoice_id: uuid.UUID,
    body: InvoicePatch,
    db: DbSession,
    user: Reviewer,
    response: Response,
    if_match: Annotated[str | None, Header(description="The invoice version you edited")] = None,
) -> InvoiceOut:
    """428 without If-Match, 412 if someone else changed it meanwhile, 422 for a value that
    can't be used. Each changed field gets an audit row; the rules run again."""
    invoice = await review.correct_invoice(
        db,
        invoice_id,
        body.changes,
        reason=body.reason,
        status=body.status,
        if_match=if_match,
        user=user,
    )
    response.headers["ETag"] = f'"{invoice.version}"'
    return InvoiceOut.model_validate(invoice)


@router.get(
    "/invoices/{invoice_id}/corrections",
    response_model=list[CorrectionOut],
    summary="Audit trail of manual corrections",
)
async def invoice_corrections(
    invoice_id: uuid.UUID, db: DbSession, _: CurrentUser
) -> list[CorrectionOut]:
    return [CorrectionOut.model_validate(c) for c in await review.corrections(db, invoice_id)]


@router.post(
    "/validation-issues/{issue_id}/resolve",
    response_model=IssueOut,
    tags=["validation"],
    summary="Mark an issue as checked",
)
async def resolve_issue(
    issue_id: uuid.UUID, db: DbSession, user: Reviewer, body: ResolveRequest | None = None
) -> IssueOut:
    issue = await review.resolve_issue(db, issue_id, user, body.note if body else None)
    return IssueOut.model_validate(issue)


@router.get(
    "/export/invoices.csv",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/csv": {}}}},
    tags=["export"],
    summary="Invoices as CSV (same filters as /invoices)",
)
async def export_invoices(db: DbSession, _: CurrentUser, filters: Filters) -> StreamingResponse:
    return StreamingResponse(
        review.export_csv(db, filters),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="invoices.csv"'},
    )
