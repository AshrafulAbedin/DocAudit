"""Extraction and validation stages for one document (worker side, sync).

    pages ─┬─ PDF / image: segment → LLM extract → evidence check → normalize
           └─ spreadsheet: map columns → rows → evidence check → normalize
          → rules + duplicates → invoices, line_items, validation_issues

Idempotent (rule 7): a run deletes the document's invoices (and with them line items and
issues) and writes them again, in one transaction. LLM errors are raised to the caller
(services/processing.py), which retries or fails the document.

Messages and event meta hold ids, counts and codes only (rule 8).
"""

import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import Select, and_, delete, false, or_, select
from sqlalchemy.orm import Session

from app.db.enums import (
    DocumentKind,
    DocumentStatus,
    EventLevel,
    ExtractionMethod,
    FileType,
    InvoiceStatus,
)
from app.db.models import Document, Invoice, LineItem, Page, ProcessingEvent, ValidationIssue
from app.db.session import SessionFactory, session_scope
from app.pipeline.extract.columns import LLMHeaderMapper, sheet_invoices
from app.pipeline.extract.evidence import EvidenceCheck, verify_evidence
from app.pipeline.extract.invoice import ExtractionInputError, extract_invoice
from app.pipeline.extract.kind import detect_kind
from app.pipeline.extract.llm_client import LLMClient, LLMConfigError, LLMError, LLMUsage
from app.pipeline.extract.normalize import (
    DateOrder,
    NormalizedInvoice,
    Separator,
    normalize_invoice,
)
from app.pipeline.extract.rules_client import RULES_MODEL
from app.pipeline.extract.schema import HEADER_FIELDS, LINE_ITEM_FIELDS, InvoiceFields
from app.pipeline.extract.segment import LLMPageClassifier, segment_pages
from app.pipeline.ingest.spreadsheet import SPREADSHEET_TYPES
from app.pipeline.validate.codes import FieldIssue, RuleCode
from app.pipeline.validate.duplicates import InvoiceKey, duplicate_file_finding, find_duplicates
from app.pipeline.validate.rules import Finding, check_invoice, needs_review
from app.services.documents import UPLOAD_STAGE
from app.services.events import new_event, set_status

logger = logging.getLogger(__name__)

EXTRACT_STAGE = "extract"
VALIDATE_STAGE = "validate"

MONEY_SCALE: Final = 4  # NUMERIC(18,4)
FINE_SCALE: Final = 6  # NUMERIC(20,6): line quantity and unit price
_MONEY: Final = ("subtotal", "tax", "discount", "shipping", "total")
DUPLICATE_CANDIDATES: Final = 50

# USD per million tokens (input, output, cache read, cache write). Only for the event's cost
# estimate; unknown models report tokens without a cost.
PRICES: Final[dict[str, tuple[Decimal, Decimal, Decimal, Decimal]]] = {
    "claude-opus-5-5": (Decimal(4), Decimal(20), Decimal("0.20"), Decimal(5)),
    "gemini-2.5-flash": (Decimal("0.30"), Decimal("2.50"), Decimal("0.075"), Decimal(0)),
    "gemini-2.5-flash-lite": (Decimal("0.10"), Decimal("0.40"), Decimal("0.025"), Decimal(0)),
}


class NoLLMConfigured(LLMConfigError):
    """A page document needs the LLM, and none is configured."""


@dataclass(slots=True)
class _Candidate:
    """One invoice, extracted and checked, before it is saved."""

    fields: InvoiceFields  # after the evidence check
    checks: Mapping[str, EvidenceCheck]
    normalized: NormalizedInvoice
    prior: list[FieldIssue]  # evidence issues
    method: ExtractionMethod
    page_start: int | None = None
    page_end: int | None = None
    source_sheet: str | None = None
    source_row: int | None = None
    model_name: str | None = None
    prompt_version: str | None = None
    raw_output: dict[str, Any] | None = None
    uncertain: bool = False
    ocr_confidence: Decimal | None = None
    kind: DocumentKind = DocumentKind.INVOICE


@dataclass(slots=True)
class ExtractionStats:
    llm_calls: int = 0
    usage: LLMUsage = field(default_factory=LLMUsage)
    model: str | None = None
    segments: int = 0
    skipped: list[str] = field(default_factory=list)  # reason codes of segments not extracted

    def meta(self) -> dict[str, Any]:
        meta: dict[str, Any] = {
            "llm_calls": self.llm_calls,
            "segments": self.segments,
            **self.usage.as_meta(),
        }
        if self.skipped:
            meta["skipped_segments"] = self.skipped
        if cost := estimated_cost(self.model, self.usage):
            meta["estimated_cost_usd"] = str(cost)
        return meta


def estimated_cost(model: str | None, usage: LLMUsage) -> Decimal | None:
    prices = PRICES.get(model or "")
    if prices is None or usage == LLMUsage():
        return None
    per_token = [price / 1_000_000 for price in prices]
    cost = (
        usage.input_tokens * per_token[0]
        + usage.output_tokens * per_token[1]
        + usage.cache_read_input_tokens * per_token[2]
        + usage.cache_creation_input_tokens * per_token[3]
    )
    return cost.quantize(Decimal("0.000001"))


@dataclass(frozen=True, slots=True)
class _Page:
    page_no: int
    text: str
    ocr_confidence: Decimal | None
    sheet_name: str | None


# --- extraction ------------------------------------------------------------------------------


def _from_pages(
    pages: Sequence[_Page],
    llm: LLMClient | None,
    date_order: DateOrder,
    currency_defaults: Mapping[str, str] | None,
    stats: ExtractionStats,
) -> list[_Candidate]:
    if llm is None:
        raise NoLLMConfigured("No LLM is configured (set ANTHROPIC_API_KEY or LLM_PROVIDER=rules)")
    classifier = LLMPageClassifier(llm)
    try:
        segments = segment_pages(pages, classifier)
    finally:
        stats.llm_calls += classifier.calls
        stats.usage += classifier.usage
    stats.segments = len(segments)
    ocr = {page.page_no: page.ocr_confidence for page in pages}

    candidates: list[_Candidate] = []
    for segment in segments:
        try:
            extraction = extract_invoice(llm, segment.pages)
        except ExtractionInputError as exc:
            stats.skipped.append(exc.reason)
            continue
        except LLMError as exc:
            stats.llm_calls += 1
            stats.usage += exc.usage
            raise
        stats.llm_calls += 1
        stats.usage += extraction.usage
        stats.model = extraction.model
        by_rules = extraction.model == RULES_MODEL  # no prompt was used
        verified = verify_evidence(extraction.fields, segment.pages)
        kind = detect_kind(segment.pages)
        # Nothing read: not an invoice (a photo, a letter)... unless its printed title says
        # it is a challan. Then it is kept, empty, for a person to fill in from the image
        # (handwritten challans often have no machine-readable value at all).
        if _is_empty(verified.fields) and kind is not DocumentKind.DELIVERY_CHALLAN:
            stats.skipped.append("no_invoice")
            continue
        confidences = [
            value for value in (ocr.get(p.page_no) for p in segment.pages) if value is not None
        ]
        candidates.append(
            _Candidate(
                fields=verified.fields,
                checks=verified.checks,
                normalized=normalize_invoice(
                    verified.fields,
                    default_date_order=date_order,
                    currency_defaults=currency_defaults,
                ),
                prior=list(verified.issues),
                method=ExtractionMethod.RULES if by_rules else ExtractionMethod.LLM,
                page_start=segment.page_start,
                page_end=segment.page_end,
                model_name=extraction.model,
                prompt_version=None if by_rules else extraction.prompt_version,
                raw_output=extraction.raw_output,
                uncertain=segment.uncertain,
                ocr_confidence=min(confidences) if confidences else None,
                kind=kind,
            )
        )
    return candidates


def _from_sheets(
    pages: Sequence[_Page],
    llm: LLMClient | None,
    file_type: FileType,
    date_order: DateOrder,
    currency_defaults: Mapping[str, str] | None,
    stats: ExtractionStats,
) -> list[_Candidate]:
    mapper = LLMHeaderMapper(llm) if llm is not None else None
    # Excel stores numbers, written with "." (ingest/table.py); a CSV is text as typed.
    separator: Separator | None = "." if file_type in {FileType.XLSX, FileType.XLS} else None
    candidates: list[_Candidate] = []
    try:
        for page in pages:
            result = sheet_invoices(page.page_no, page.text, mapper)
            stats.segments += len(result.invoices)
            for found in result.invoices:
                verified = verify_evidence(found.fields, [page])
                candidates.append(
                    _Candidate(
                        fields=verified.fields,
                        checks=verified.checks,
                        normalized=normalize_invoice(
                            verified.fields,
                            default_date_order=date_order,
                            decimal_separator=separator,
                            currency_defaults=currency_defaults,
                        ),
                        prior=list(verified.issues),
                        method=ExtractionMethod.SPREADSHEET,
                        page_start=page.page_no,
                        page_end=page.page_no,
                        source_sheet=page.sheet_name,
                        source_row=found.row_start,
                    )
                )
    finally:
        if mapper is not None:
            stats.llm_calls += mapper.calls
            stats.usage += mapper.usage
    return candidates


def _is_empty(fields: InvoiceFields) -> bool:
    """Nothing proven at all: the segment isn't an invoice (terms page, cover letter)."""
    no_header = all(value.value is None for value in fields.header().values())
    no_lines = all(
        all(getattr(item, name) is None for name in LINE_ITEM_FIELDS) for item in fields.line_items
    )
    return no_header and no_lines


# --- saving ----------------------------------------------------------------------------------


def _fits(value: Decimal | None, scale: int) -> bool:
    if value is None:
        return True
    exponent = value.normalize().as_tuple().exponent
    return not isinstance(exponent, int) or -exponent <= scale


def _precision_findings(inv: NormalizedInvoice) -> tuple[NormalizedInvoice, list[Finding]]:
    """Values with more decimals than their column holds are not stored rounded."""
    findings: list[Finding] = []
    message = "More decimal places than can be stored exactly; not rounded, left empty"
    changes: dict[str, Any] = {}
    for name in _MONEY:
        if not _fits(getattr(inv, name), MONEY_SCALE):
            changes[name] = None
            findings.append(Finding(RuleCode.INVALID_NUMBER, name, message))
    items = []
    for i, item in enumerate(inv.line_items):
        item_changes: dict[str, Any] = {}
        for name, scale in (
            ("quantity", FINE_SCALE),
            ("unit_price", FINE_SCALE),
            ("amount", MONEY_SCALE),
        ):
            if not _fits(getattr(item, name), scale):
                item_changes[name] = None
                findings.append(
                    Finding(RuleCode.INVALID_NUMBER, f"line_items[{i}].{name}", message)
                )
        items.append(replace(item, **item_changes) if item_changes else item)
    return replace(inv, **changes, line_items=tuple(items)), findings


def _evidence(fields: InvoiceFields, checks: Mapping[str, EvidenceCheck]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in HEADER_FIELDS:
        value = getattr(fields, name)
        check = checks.get(name)
        if value.evidence is not None and check is not None and check.verified:
            out[name] = {
                "page": value.evidence.page,
                "quote": value.evidence.quote,
                "start": check.start,
                "end": check.end,
                "score": check.score,
            }
    return out


def _new_invoice(
    document_id: uuid.UUID, seq: int, c: _Candidate, inv: NormalizedInvoice
) -> Invoice:
    header = c.fields.header()
    invoice = Invoice(
        id=uuid.uuid4(),
        document_id=document_id,
        seq=seq,
        page_start=c.page_start,
        page_end=c.page_end,
        source_sheet=c.source_sheet,
        source_row=c.source_row,
        invoice_number=inv.invoice_number,
        invoice_number_norm=inv.invoice_number_norm,
        invoice_date=inv.invoice_date,
        supplier_name=inv.supplier_name,
        supplier_norm=inv.supplier_norm,
        customer_name=inv.customer_name,
        subtotal=inv.subtotal,
        tax=inv.tax,
        discount=inv.discount,
        shipping=inv.shipping,
        total=inv.total,
        currency=inv.currency,
        raw_values={name: value.value for name, value in header.items() if value.value},
        field_confidence={name: value.confidence for name, value in header.items() if value.value},
        evidence=_evidence(c.fields, c.checks),
        extraction_method=c.method,
        document_kind=c.kind,
        model_name=c.model_name,
        prompt_version=c.prompt_version,
        raw_output=c.raw_output,
        warnings=list(c.fields.warnings),
    )
    for i, (raw, value) in enumerate(zip(c.fields.line_items, inv.line_items, strict=True)):
        check = c.checks.get(f"line_items[{i}]")
        evidence = None
        if raw.evidence is not None and check is not None and check.verified:
            evidence = {
                "page": raw.evidence.page,
                "quote": raw.evidence.quote,
                "start": check.start,
                "end": check.end,
            }
        invoice.line_items.append(
            LineItem(
                line_no=i + 1,
                description=value.description,
                quantity=value.quantity,
                unit_price=value.unit_price,
                amount=value.amount,
                raw_values={n: getattr(raw, n) for n in LINE_ITEM_FIELDS if getattr(raw, n)},
                confidence=Decimal(str(round(raw.confidence, 4))),
                evidence=evidence,
            )
        )
    return invoice


def issue_row(invoice_id: uuid.UUID, finding: Finding) -> ValidationIssue:
    return ValidationIssue(
        invoice_id=invoice_id,
        rule_code=finding.code,
        severity=finding.severity,
        field=finding.field,
        message=finding.message,
        expected=finding.expected,
        actual=finding.actual,
        details=dict(finding.details),
    )


def duplicate_candidates(
    invoice: Invoice, *, all_documents: bool = False
) -> Select[uuid.UUID, uuid.UUID, str | None, str | None, Decimal | None, date | None]:
    """Saved invoices that may be the same one: same number key, or same total within 3
    days. By default only any other document's or an earlier one (lower seq) in this
    document, so the invoice processed second is the one flagged (upload time can't decide:
    every file of one upload has the same created_at). `all_documents`: after a manual
    correction, compare with everything else."""
    by_number = (
        Invoice.invoice_number_norm == invoice.invoice_number_norm
        if invoice.invoice_number_norm
        else false()
    )
    by_amount = (
        and_(
            Invoice.total == invoice.total,
            Invoice.invoice_date.between(
                invoice.invoice_date - timedelta(days=3), invoice.invoice_date + timedelta(days=3)
            ),
        )
        if invoice.total is not None and invoice.invoice_date is not None
        else false()
    )
    query = select(
        Invoice.id,
        Invoice.document_id,
        Invoice.supplier_norm,
        Invoice.invoice_number_norm,
        Invoice.total,
        Invoice.invoice_date,
    ).where(
        or_(by_number, by_amount),
        Invoice.id != invoice.id,
        Invoice.status != InvoiceStatus.REJECTED,
        # Same kind of source only: an accounting export listing the invoices of a PDF is
        # not a duplicate of them (comparing those is what cross-verification is for).
        # Two exports with the same rows, or two copies of one invoice, still are.
        (Invoice.extraction_method == ExtractionMethod.SPREADSHEET)
        if invoice.extraction_method is ExtractionMethod.SPREADSHEET
        else (Invoice.extraction_method != ExtractionMethod.SPREADSHEET),
    )
    if not all_documents:
        query = query.where(
            or_(Invoice.document_id != invoice.document_id, Invoice.seq < invoice.seq)
        )
    return query.limit(DUPLICATE_CANDIDATES)


def key_of(invoice: Invoice) -> InvoiceKey:
    return InvoiceKey(
        invoice.id,
        invoice.document_id,
        invoice.supplier_norm,
        invoice.invoice_number_norm,
        invoice.total,
        invoice.invoice_date,
    )


def duplicate_findings(session: Session, invoice: Invoice) -> list[Finding]:
    rows = session.execute(duplicate_candidates(invoice)).all()
    return find_duplicates(key_of(invoice), [InvoiceKey(*row) for row in rows])


def earlier_copy(session: Session, document: Document) -> uuid.UUID | None:
    """The document this file is a copy of. The upload recorded it (`duplicate_of` in the
    upload event, in upload order). Without that record: another document with the same
    bytes that was already processed. Never upload time alone: one upload's files share it."""
    recorded = session.scalar(
        select(ProcessingEvent.meta["duplicate_of"].astext).where(
            ProcessingEvent.document_id == document.id,
            ProcessingEvent.stage == UPLOAD_STAGE,
            ProcessingEvent.meta["duplicate_of"].astext.is_not(None),
        )
    )
    if recorded:
        return uuid.UUID(recorded)
    return session.scalars(
        select(Document.id)
        .where(
            Document.sha256 == document.sha256,
            Document.id != document.id,
            Document.status.in_([DocumentStatus.COMPLETED, DocumentStatus.NEEDS_REVIEW]),
        )
        .order_by(Document.created_at, Document.id)
        .limit(1)
    ).first()


def _save(
    session: Session, document: Document, candidates: Sequence[_Candidate], today: date
) -> list[Invoice]:
    session.execute(delete(Invoice).where(Invoice.document_id == document.id))
    copy_of = earlier_copy(session, document)
    saved: list[Invoice] = []
    findings_by_invoice: dict[uuid.UUID, list[Finding]] = {}
    for seq, candidate in enumerate(candidates, start=1):
        normalized, precision = _precision_findings(candidate.normalized)
        invoice = _new_invoice(document.id, seq, candidate, normalized)
        findings = precision + check_invoice(
            normalized,
            today=today,
            prior=candidate.prior,
            confidence={name: v.confidence for name, v in candidate.fields.header().items()},
            ocr_confidence=candidate.ocr_confidence,
            segmentation_uncertain=candidate.uncertain,
            kind=candidate.kind,
        )
        if copy_of is not None:
            findings.append(duplicate_file_finding(copy_of))
        session.add(invoice)
        saved.append(invoice)
        findings_by_invoice[invoice.id] = findings
    session.flush()  # duplicates are looked up in SQL, this document's invoices included

    for invoice in saved:
        findings = findings_by_invoice[invoice.id]
        findings.extend(duplicate_findings(session, invoice))
        blocking = needs_review(findings, invoice.document_kind)
        invoice.status = InvoiceStatus.NEEDS_REVIEW if blocking else InvoiceStatus.OK
        session.add_all(issue_row(invoice.id, finding) for finding in findings)
    return saved


# --- the stage -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StageResult:
    status: DocumentStatus  # COMPLETED or NEEDS_REVIEW
    invoices: int
    needs_review: int


def extract_and_validate(
    document_id: uuid.UUID,
    factory: SessionFactory | None,
    llm: LLMClient | None,
    *,
    date_order: DateOrder = "DMY",
    currency_defaults: Mapping[str, str] | None = None,
    today: date | None = None,
) -> StageResult | None:
    """None if the document disappeared meanwhile. Raises LLMError (incl. NoLLMConfigured)."""
    today = today or datetime.now(UTC).date()
    with session_scope(factory) as session:
        document = session.get(Document, document_id)
        if document is None:
            return None
        file_type = document.file_type
        pages = [
            _Page(row.page_no, row.text, row.ocr_confidence, row.sheet_name)
            for row in session.execute(
                select(Page.page_no, Page.text, Page.ocr_confidence, Page.sheet_name)
                .where(Page.document_id == document_id)
                .order_by(Page.page_no)
            )
        ]
        set_status(session, document_id, DocumentStatus.EXTRACTING)
        session.add(new_event(document_id, EXTRACT_STAGE, "extraction started"))

    stats = ExtractionStats()
    if file_type in SPREADSHEET_TYPES:
        candidates = _from_sheets(pages, llm, file_type, date_order, currency_defaults, stats)
    else:
        candidates = _from_pages(pages, llm, date_order, currency_defaults, stats)

    with session_scope(factory) as session:
        set_status(session, document_id, DocumentStatus.VALIDATING)
        session.add(
            new_event(
                document_id,
                EXTRACT_STAGE,
                "extraction finished",
                level=EventLevel.WARN if stats.skipped else EventLevel.INFO,
                meta={"invoices": len(candidates), **stats.meta()},
            )
        )

    with session_scope(factory) as session:
        document = session.get(Document, document_id, with_for_update=True)
        if document is None:
            return None
        saved = _save(session, document, candidates, today)
        flagged = sum(invoice.status is InvoiceStatus.NEEDS_REVIEW for invoice in saved)
        review = flagged > 0 or not saved or bool(stats.skipped)
        session.add(
            new_event(
                document_id,
                VALIDATE_STAGE,
                "validation finished" if saved else "no invoice found in the document",
                level=EventLevel.INFO if saved else EventLevel.WARN,
                meta={"invoices": len(saved), "needs_review": flagged},
            )
        )
    status = DocumentStatus.NEEDS_REVIEW if review else DocumentStatus.COMPLETED
    return StageResult(status, len(saved), flagged)
