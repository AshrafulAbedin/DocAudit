"""Invoices for people: listing, detail, manual corrections, resolving issues, export.

Corrections (PATCH /invoices/{id}):
  * optimistic locking: the client sends the `version` it saw in If-Match; another edit in
    between → 412, nothing changed
  * all-or-nothing: every value is checked first (money "1150.00", ISO dates, ISO currency)
  * one append-only `corrections` row per changed field (old and new value, user, reason)
  * re-validation: the computed rules and duplicate checks run again on the new values;
    extraction issues on a corrected field (unverified, ambiguous, unreadable...) are
    resolved by the correction; an issue a person already resolved is not raised again
  * the invoice is `reviewed` when nothing blocking is left (or the status sent), and the
    document's status follows its invoices

Never logs document content: ids and field names only (rule 8).
"""

import csv
import io
import logging
import re
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from http import HTTPStatus
from typing import Any, Final, Literal

from sqlalchemy import ColumnElement, Select, delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import AppError, ErrorCode
from app.core.money import money_text
from app.db.enums import DocumentStatus, InvoiceStatus
from app.db.models import Correction, Document, Invoice, LineItem, User, ValidationIssue
from app.pipeline.extract.normalize import (
    ISO_4217,
    NormalizedInvoice,
    NormalizedLineItem,
    normalize_invoice_number,
    normalize_supplier,
)
from app.pipeline.validate.codes import FieldIssue, RuleCode
from app.pipeline.validate.duplicates import InvoiceKey, find_duplicates
from app.pipeline.validate.rules import COMPUTED_CODES, Finding, check_invoice, needs_review
from app.services.invoices import duplicate_candidates, issue_row, key_of

logger = logging.getLogger(__name__)

Kind = Literal["text", "date", "money", "fine", "currency"]
HEADER_FIELDS: Final[dict[str, Kind]] = {
    "invoice_number": "text",
    "invoice_date": "date",
    "supplier_name": "text",
    "customer_name": "text",
    "subtotal": "money",
    "tax": "money",
    "discount": "money",
    "shipping": "money",
    "total": "money",
    "currency": "currency",
}
LINE_FIELDS: Final[dict[str, Kind]] = {
    "description": "text",
    "quantity": "fine",
    "unit_price": "fine",
    "amount": "money",
}
_LINE_PATH = re.compile(r"^line_items\[(\d{1,5})\]\.([a-z_]+)$")  # 0-based, like issue paths
_MONEY = re.compile(r"^-?\d{1,14}(?:\.\d{1,4})?$")
_FINE = re.compile(r"^-?\d{1,14}(?:\.\d{1,6})?$")
_DMY_DATE = re.compile(r"^(\d{2})-(\d{2})-(\d{4})$")
MAX_TEXT = 500
DUPLICATE_CODES: Final = frozenset({RuleCode.DUPLICATE_INVOICE, RuleCode.POSSIBLE_DUPLICATE})
RECOMPUTED: Final = COMPUTED_CODES | DUPLICATE_CODES
SORTS: Final = {
    "invoice_date": Invoice.invoice_date,
    "total": Invoice.total,
    "created_at": Invoice.created_at,
    "supplier_name": Invoice.supplier_name,
    "invoice_number": Invoice.invoice_number,
}


def _not_found(what: str = "Invoice") -> AppError:
    return AppError(ErrorCode.NOT_FOUND, f"{what} not found", status_code=HTTPStatus.NOT_FOUND)


# --- listing -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class InvoiceFilters:
    supplier: str | None = None
    number: str | None = None
    q: str | None = None  # full-text over number, supplier and customer
    date_from: date | None = None
    date_to: date | None = None
    amount_min: Decimal | None = None
    amount_max: Decimal | None = None
    currency: str | None = None
    status: Sequence[InvoiceStatus] = ()
    document_id: uuid.UUID | None = None
    rule_code: str | None = None  # has an unresolved issue with this code
    sort: str = "-created_at"


def _conditions(f: InvoiceFilters) -> list[ColumnElement[bool]]:
    where: list[ColumnElement[bool]] = []
    if f.supplier and f.supplier.strip():
        norm = normalize_supplier(f.supplier) or ""
        where.append(
            or_(
                Invoice.supplier_name.ilike(f"%{_like(f.supplier.strip())}%"),
                Invoice.supplier_norm.op("%")(norm),  # pg_trgm similarity: typos, word order
            )
        )
    if f.number and (key := normalize_invoice_number(f.number)):
        where.append(Invoice.invoice_number_norm.like(f"%{_like(key)}%"))
    if f.q and f.q.strip():
        where.append(Invoice.search_tsv.op("@@")(func.plainto_tsquery("simple", f.q.strip())))
    if f.date_from:
        where.append(Invoice.invoice_date >= f.date_from)
    if f.date_to:
        where.append(Invoice.invoice_date <= f.date_to)
    if f.amount_min is not None:
        where.append(Invoice.total >= f.amount_min)
    if f.amount_max is not None:
        where.append(Invoice.total <= f.amount_max)
    if f.currency:
        where.append(Invoice.currency == f.currency.strip().upper())
    if f.status:
        where.append(Invoice.status.in_(list(f.status)))
    if f.document_id:
        where.append(Invoice.document_id == f.document_id)
    if f.rule_code:
        where.append(
            exists().where(
                ValidationIssue.invoice_id == Invoice.id,
                ValidationIssue.rule_code == f.rule_code,
                ValidationIssue.resolved.is_(False),
            )
        )
    return where


def _like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _ordered(query: Select[Any], sort: str) -> Select[Any]:
    descending = sort.startswith("-")
    column = SORTS.get(sort.lstrip("-"))
    if column is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"Unknown sort {sort!r}",
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            details={"allowed": sorted(SORTS) + [f"-{k}" for k in sorted(SORTS)]},
        )
    order = column.desc().nulls_last() if descending else column.asc().nulls_last()
    return query.order_by(order, Invoice.id)


async def list_invoices(
    db: AsyncSession, filters: InvoiceFilters, limit: int, offset: int
) -> tuple[list[Invoice], int]:
    where = _conditions(filters)
    total = await db.scalar(select(func.count()).select_from(Invoice).where(*where)) or 0
    query = _ordered(select(Invoice).where(*where), filters.sort).limit(limit).offset(offset)
    return list(await db.scalars(query)), total


async def iter_invoices(db: AsyncSession, filters: InvoiceFilters) -> AsyncIterator[Invoice]:
    query = _ordered(select(Invoice).where(*_conditions(filters)), filters.sort)
    async for invoice in await db.stream_scalars(query.execution_options(yield_per=500)):
        yield invoice


# --- detail --------------------------------------------------------------------------------


def _with_children(query: Select[Invoice]) -> Select[Invoice]:
    # populate_existing: objects already in the session are reloaded, so columns the database
    # changed (updated_at) are never lazy-loaded later (impossible on an async session).
    return query.options(
        selectinload(Invoice.line_items), selectinload(Invoice.issues)
    ).execution_options(populate_existing=True)


async def get_invoice(db: AsyncSession, invoice_id: uuid.UUID) -> Invoice:
    invoice = await db.scalar(_with_children(select(Invoice).where(Invoice.id == invoice_id)))
    if invoice is None:
        raise _not_found()
    return invoice


async def document_invoices(db: AsyncSession, document_id: uuid.UUID) -> list[Invoice]:
    if await db.get(Document, document_id) is None:
        raise _not_found("Document")
    query = _with_children(
        select(Invoice).where(Invoice.document_id == document_id).order_by(Invoice.seq)
    )
    return list(await db.scalars(query))


async def corrections(db: AsyncSession, invoice_id: uuid.UUID) -> list[Correction]:
    if await db.get(Invoice, invoice_id) is None:
        raise _not_found()
    query = (
        select(Correction)
        .where(Correction.invoice_id == invoice_id)
        # One PATCH = one transaction = one created_at: order by the version it produced,
        # field changes before the status change they led to.
        .order_by(
            Correction.created_at,
            Correction.invoice_version,
            Correction.field_path == "status",
            Correction.field_path,
        )
    )
    return list(await db.scalars(query))


# --- corrections ---------------------------------------------------------------------------


def parse_value(kind: Kind, raw: str | None) -> Any:
    """The typed value for a corrected field. Raises ValueError with a user-safe reason."""
    if raw is None:
        return None
    text = raw.strip()
    if kind == "text":
        if len(text) > MAX_TEXT:
            raise ValueError(f"at most {MAX_TEXT} characters")
        return text or None
    if not text:
        return None
    if kind == "money":
        if not _MONEY.match(text):
            raise ValueError("an amount like 1150.00 (no separators, at most 4 decimals)")
        return Decimal(text)
    if kind == "fine":
        if not _FINE.match(text):
            raise ValueError("a number like 2.5 (no separators, at most 6 decimals)")
        return Decimal(text)
    if kind == "date":
        try:
            if match := _DMY_DATE.match(text):
                value = date(int(match[3]), int(match[2]), int(match[1]))
            else:
                value = date.fromisoformat(text)
        except ValueError:
            raise ValueError("a date as DD-MM-YYYY (e.g. 15-06-2026)") from None
        if not 1900 <= value.year <= 2100:
            raise ValueError("a date between 1900 and 2100")
        return value
    code = text.upper()
    if code not in ISO_4217:
        raise ValueError("an ISO-4217 currency code such as USD, EUR or BDT")
    return code


def as_json(value: Any) -> Any:
    if isinstance(value, Decimal):
        return money_text(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, Decimal) and isinstance(b, Decimal):
        return a == b
    return bool(a == b)


def _parse_if_match(if_match: str | None) -> int:
    if if_match is None:
        raise AppError(
            ErrorCode.PRECONDITION_REQUIRED,
            "Send the invoice version you edited in the If-Match header",
            status_code=HTTPStatus.PRECONDITION_REQUIRED,
        )
    text = if_match.strip().removeprefix("W/").strip('"')
    if not text.isdigit():
        raise AppError(
            ErrorCode.PRECONDITION_REQUIRED,
            "If-Match must be the invoice version, e.g. If-Match: 3",
            status_code=HTTPStatus.PRECONDITION_REQUIRED,
        )
    return int(text)


@dataclass(frozen=True, slots=True)
class _Change:
    path: str
    target: Invoice | LineItem
    attr: str
    value: Any


def _plan(invoice: Invoice, changes: dict[str, str | None]) -> list[_Change]:
    lines = {line.line_no: line for line in invoice.line_items}
    plan: list[_Change] = []
    problems: dict[str, str] = {}
    for path, raw in changes.items():
        target: Invoice | LineItem
        if path in HEADER_FIELDS:
            target, attr, kind = invoice, path, HEADER_FIELDS[path]
        elif (match := _LINE_PATH.match(path)) and match[2] in LINE_FIELDS:
            line = lines.get(int(match[1]) + 1)
            if line is None:
                problems[path] = "no such line item"
                continue
            target, attr, kind = line, match[2], LINE_FIELDS[match[2]]
        else:
            problems[path] = "not an editable field"
            continue
        try:
            plan.append(_Change(path, target, attr, parse_value(kind, raw)))
        except ValueError as exc:
            problems[path] = f"expected {exc}"
    if problems:
        raise AppError(
            ErrorCode.INVALID_FIELD,
            "Some values can't be used",
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            details={"fields": problems},
        )
    return plan


def normalized_view(invoice: Invoice) -> NormalizedInvoice:
    """The saved typed values, in the shape the rules take."""
    return NormalizedInvoice(
        invoice_number=invoice.invoice_number,
        invoice_number_norm=invoice.invoice_number_norm,
        invoice_date=invoice.invoice_date,
        supplier_name=invoice.supplier_name,
        supplier_norm=invoice.supplier_norm,
        customer_name=invoice.customer_name,
        subtotal=invoice.subtotal,
        tax=invoice.tax,
        discount=invoice.discount,
        shipping=invoice.shipping,
        total=invoice.total,
        currency=invoice.currency,
        line_items=tuple(
            NormalizedLineItem(line.description, line.quantity, line.unit_price, line.amount)
            for line in sorted(invoice.line_items, key=lambda line: line.line_no)
        ),
        issues=(),
        decimal_separator=None,
        date_order=None,
    )


def _finding(issue: ValidationIssue) -> Finding:
    return Finding(
        RuleCode(issue.rule_code), issue.field, issue.message, issue.expected, issue.actual
    )


def _signature(
    code: str, field: str | None, expected: str | None, actual: str | None
) -> tuple[Any, ...]:
    return (code, field, expected, actual)


async def _revalidate(
    db: AsyncSession, invoice: Invoice, changed: set[str], user: User, today: date
) -> None:
    now = datetime.now(UTC)
    for issue in invoice.issues:
        # A person corrected this value: its extraction issues are settled.
        if not issue.resolved and issue.field in changed and issue.rule_code not in RECOMPUTED:
            issue.resolved, issue.resolved_by, issue.resolved_at = True, user.id, now
            issue.details = {**issue.details, "resolved_by_correction": True}

    keep = [i for i in invoice.issues if i.resolved or i.rule_code not in RECOMPUTED]
    prior = [
        FieldIssue(i.field, RuleCode(i.rule_code), i.message)
        for i in keep
        if not i.resolved and i.field is not None
    ]
    findings = [
        f
        for f in check_invoice(
            normalized_view(invoice), today=today, prior=prior, kind=invoice.document_kind
        )
        if f.code in COMPUTED_CODES
    ]
    rows = (await db.execute(duplicate_candidates(invoice, all_documents=True))).all()
    findings += find_duplicates(key_of(invoice), [InvoiceKey(*row) for row in rows])

    accepted = {_signature(i.rule_code, i.field, i.expected, i.actual) for i in keep if i.resolved}
    await db.execute(
        delete(ValidationIssue).where(
            ValidationIssue.invoice_id == invoice.id,
            ValidationIssue.resolved.is_(False),
            ValidationIssue.rule_code.in_([code.value for code in RECOMPUTED]),
        )
    )
    for finding in findings:
        if (
            _signature(finding.code, finding.field, finding.expected, finding.actual)
            not in accepted
        ):
            db.add(issue_row(invoice.id, finding))


async def _blocking(db: AsyncSession, invoice: Invoice) -> bool:
    open_issues = await db.scalars(
        select(ValidationIssue).where(
            ValidationIssue.invoice_id == invoice.id, ValidationIssue.resolved.is_(False)
        )
    )
    return needs_review((_finding(issue) for issue in open_issues), invoice.document_kind)


async def _sync_document_status(db: AsyncSession, document_id: uuid.UUID) -> None:
    document = await db.get(Document, document_id, with_for_update=True)
    if document is None or document.status not in {
        DocumentStatus.COMPLETED,
        DocumentStatus.NEEDS_REVIEW,
    }:
        return
    pending = await db.scalar(
        select(func.count())
        .select_from(Invoice)
        .where(Invoice.document_id == document_id, Invoice.status == InvoiceStatus.NEEDS_REVIEW)
    )
    document.status = DocumentStatus.NEEDS_REVIEW if pending else DocumentStatus.COMPLETED


async def _settle_status(
    db: AsyncSession, invoice: Invoice, requested: Literal["reviewed", "rejected"] | None
) -> None:
    await db.flush()
    if requested is not None:
        invoice.status = InvoiceStatus(requested)
    elif invoice.status is InvoiceStatus.REJECTED:
        return  # stays rejected until someone changes that on purpose
    elif await _blocking(db, invoice):
        invoice.status = InvoiceStatus.NEEDS_REVIEW
    else:
        invoice.status = InvoiceStatus.REVIEWED


async def correct_invoice(
    db: AsyncSession,
    invoice_id: uuid.UUID,
    changes: dict[str, str | None],
    *,
    reason: str | None,
    status: Literal["reviewed", "rejected"] | None,
    if_match: str | None,
    user: User,
    today: date | None = None,
) -> Invoice:
    expected = _parse_if_match(if_match)
    invoice = await db.scalar(
        _with_children(select(Invoice).where(Invoice.id == invoice_id)).with_for_update()
    )
    if invoice is None:
        raise _not_found()
    if expected != invoice.version:
        raise AppError(
            ErrorCode.VERSION_CONFLICT,
            "The invoice was changed by someone else; reload it and try again",
            status_code=HTTPStatus.PRECONDITION_FAILED,
            details={"current_version": invoice.version, "your_version": expected},
        )
    plan = _plan(invoice, changes)
    if not plan and status is None:
        raise AppError(
            ErrorCode.INVALID_FIELD,
            "Nothing to change",
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
        )

    new_version = invoice.version + 1
    changed: set[str] = set()
    for change in plan:
        old = getattr(change.target, change.attr)
        if _same(old, change.value):
            continue
        setattr(change.target, change.attr, change.value)
        changed.add(change.path)
        db.add(
            Correction(
                invoice_id=invoice.id,
                field_path=change.path,
                old_value=as_json(old),
                new_value=as_json(change.value),
                reason=reason,
                user_id=user.id,
                invoice_version=new_version,
            )
        )
    if "invoice_number" in changed:
        invoice.invoice_number_norm = normalize_invoice_number(invoice.invoice_number)
    if "supplier_name" in changed:
        invoice.supplier_norm = normalize_supplier(invoice.supplier_name)

    if changed:
        await _revalidate(db, invoice, changed, user, today or datetime.now(UTC).date())
    old_status = invoice.status
    if changed or status is not None:
        await _settle_status(db, invoice, status)
    if invoice.status is not old_status:
        db.add(
            Correction(
                invoice_id=invoice.id,
                field_path="status",
                old_value=old_status.value,
                new_value=invoice.status.value,
                reason=reason,
                user_id=user.id,
                invoice_version=new_version,
            )
        )
    if not changed and invoice.status is old_status:
        raise AppError(
            ErrorCode.INVALID_FIELD,
            "Nothing to change",
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
        )
    invoice.version = new_version
    await _sync_document_status(db, invoice.document_id)
    await db.commit()
    logger.info(
        "invoice corrected",
        extra={"invoice_id": str(invoice.id), "fields": sorted(changed), "version": new_version},
    )
    return await get_invoice(db, invoice_id)  # reloads it (populate_existing)


async def resolve_issue(
    db: AsyncSession, issue_id: uuid.UUID, user: User, note: str | None
) -> ValidationIssue:
    issue = await db.get(ValidationIssue, issue_id, with_for_update=True)
    if issue is None:
        raise _not_found("Validation issue")
    if not issue.resolved:
        issue.resolved, issue.resolved_by, issue.resolved_at = True, user.id, datetime.now(UTC)
        if note:
            issue.details = {**issue.details, "note": note}
        invoice = await db.get(Invoice, issue.invoice_id, with_for_update=True)
        if invoice is not None and invoice.status is InvoiceStatus.NEEDS_REVIEW:
            await db.flush()
            if not await _blocking(db, invoice):
                invoice.status = InvoiceStatus.REVIEWED
                invoice.version += 1
            await _sync_document_status(db, invoice.document_id)
        await db.commit()
    await db.refresh(issue)
    return issue


# --- export --------------------------------------------------------------------------------

EXPORT_COLUMNS: Final = (
    "id",
    "document_id",
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "customer_name",
    "currency",
    "subtotal",
    "tax",
    "discount",
    "shipping",
    "total",
    "status",
)
_FORMULA_START: Final = ("=", "+", "-", "@", "\t", "\r")


def _cell(value: Any) -> str:
    """CSV cell. Text that a spreadsheet would run as a formula is prefixed with ' (CSV
    injection); numbers stay numbers, so "-150.00" is left alone."""
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return money_text(value)
    if isinstance(value, date):
        return value.strftime("%d-%m-%Y")
    text = str(value.value if hasattr(value, "value") else value)
    return f"'{text}" if text.startswith(_FORMULA_START) else text


async def export_csv(db: AsyncSession, filters: InvoiceFilters) -> AsyncIterator[str]:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(EXPORT_COLUMNS)
    yield buffer.getvalue()
    async for invoice in iter_invoices(db, filters):
        buffer.seek(0)
        buffer.truncate()
        writer.writerow(_cell(getattr(invoice, column)) for column in EXPORT_COLUMNS)
        yield buffer.getvalue()
