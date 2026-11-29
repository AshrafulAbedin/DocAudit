"""Extraction + validation stage through the real pipeline, on the test DB, with FakeLLM."""

import io
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db import session as db_session
from app.db.enums import (
    DocumentErrorCode,
    DocumentKind,
    DocumentStatus,
    ExtractionMethod,
    FileType,
    InvoiceStatus,
)
from app.db.models import Document, Invoice, ProcessingEvent, ValidationIssue
from app.pipeline.extract.llm_client import LLMRateLimitError, LLMRefusalError
from app.pipeline.extract.rules_client import RULES_MODEL, RulesClient
from app.services import invoices as invoice_stage
from app.services import processing
from app.services.processing import Outcome, RetryLater
from app.services.storage import LocalStorage
from app.workers import tasks
from tests.fakes import FakeLLM, FakeOcr, invoice_reply
from tests.pdf_factory import INVOICE_TEXT, make_pdf
from tests.sheet_factory import INVOICE_ROWS, make_csv, make_xlsx

pytestmark = pytest.mark.integration

PDF = make_pdf([INVOICE_TEXT])


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path / "storage")


@pytest.fixture(autouse=True)
def _fake_ocr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(processing, "default_ocr_engine", FakeOcr)


def add(
    factory: sessionmaker[Session],
    storage: LocalStorage,
    data: bytes = PDF,
    file_type: FileType = FileType.PDF,
    sha256: str | None = None,
) -> uuid.UUID:
    key = storage.save(io.BytesIO(data), extension="bin", max_bytes=10**8).key
    with factory() as session:
        doc = Document(
            id=uuid.uuid4(),
            original_filename="x",
            storage_key=key,
            sha256=sha256 or uuid.uuid4().hex * 2,
            mime_type="application/octet-stream",
            file_type=file_type,
            size_bytes=len(data),
        )
        session.add(doc)
        session.commit()
        return doc.id


def run(factory: sessionmaker[Session], storage: LocalStorage, doc_id: uuid.UUID) -> Outcome:
    return processing.process_document(doc_id, factory, storage=storage)


def invoices(factory: sessionmaker[Session], doc_id: uuid.UUID) -> list[Invoice]:
    with factory() as session:
        rows = session.scalars(
            select(Invoice).where(Invoice.document_id == doc_id).order_by(Invoice.seq)
        ).all()
        for row in rows:
            _ = row.line_items, row.issues  # load before the session closes
        return list(rows)


def status(factory: sessionmaker[Session], doc_id: uuid.UUID) -> Document:
    with factory() as session:
        doc = session.get(Document, doc_id)
        assert doc is not None
        return doc


def codes(invoice: Invoice) -> set[str]:
    return {issue.rule_code for issue in invoice.issues}


# --- PDF -----------------------------------------------------------------------------------


def test_pdf_invoice_is_extracted_checked_and_saved(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, fake_llm: FakeLLM
) -> None:
    doc_id = add(db_sessionmaker, storage)

    assert run(db_sessionmaker, storage, doc_id) is Outcome.COMPLETED

    assert status(db_sessionmaker, doc_id).status is DocumentStatus.COMPLETED
    (invoice,) = invoices(db_sessionmaker, doc_id)
    assert invoice.invoice_number == "INV-2026-0042"
    assert invoice.invoice_number_norm == "INV20260042"
    assert invoice.supplier_norm == "acme supplies"
    assert str(invoice.invoice_date) == "2026-11-01"
    assert (invoice.subtotal, invoice.tax, invoice.total) == (
        Decimal("1000.0000"),
        Decimal("150.0000"),
        Decimal("1150.0000"),
    )
    assert invoice.currency == "USD"
    assert invoice.raw_values["total"] == "1,150.00"  # as printed, next to the typed value
    assert invoice.extraction_method is ExtractionMethod.LLM
    assert invoice.prompt_version == "extract_invoice_v1"
    assert invoice.model_name == "fake-llm"
    assert invoice.raw_output == invoice_reply()
    assert (invoice.page_start, invoice.page_end) == (1, 1)
    assert invoice.evidence["total"]["quote"] == "Total Due: 1,150.00 USD"
    assert invoice.evidence["total"]["start"] is not None  # offsets for highlighting
    assert invoice.status is InvoiceStatus.OK
    assert codes(invoice) == {"MISSING_OPTIONAL_FIELD"}  # customer: info only
    assert [r.purpose for r in fake_llm.requests] == ["extract_invoice_v1"]


def test_extraction_event_records_tokens(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    doc_id = add(db_sessionmaker, storage)
    run(db_sessionmaker, storage, doc_id)
    with db_sessionmaker() as session:
        finished = session.scalars(
            select(ProcessingEvent).where(
                ProcessingEvent.document_id == doc_id,
                ProcessingEvent.message == "extraction finished",
            )
        ).one()
    assert finished.meta["llm_calls"] == 1
    assert finished.meta["input_tokens"] > 0
    assert finished.meta["invoices"] == 1


def test_hallucinated_values_are_removed_and_flagged(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, fake_llm: FakeLLM
) -> None:
    fake_llm.replies.append(
        invoice_reply(
            customer_name={
                "value": "Globex Corp",
                "confidence": 0.9,
                "evidence": {"page": 1, "quote": "Bill To: Globex Corp"},
            },
            total={
                "value": "1,250.00",
                "confidence": 0.9,
                "evidence": {"page": 1, "quote": "Total Due: 1,150.00 USD"},
            },
        )
    )
    doc_id = add(db_sessionmaker, storage)
    run(db_sessionmaker, storage, doc_id)

    (invoice,) = invoices(db_sessionmaker, doc_id)
    assert invoice.customer_name is None and invoice.total is None
    assert "total" not in invoice.raw_values
    unverified = {i.field for i in invoice.issues if i.rule_code == "UNVERIFIED_EVIDENCE"}
    assert unverified == {"customer_name", "total"}
    assert invoice.status is InvoiceStatus.NEEDS_REVIEW
    assert status(db_sessionmaker, doc_id).status is DocumentStatus.NEEDS_REVIEW
    assert invoice.raw_output is not None  # the original reply is kept for audit
    assert invoice.raw_output["total"]["value"] == "1,250.00"


def test_computed_values_never_replace_extracted_ones(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, fake_llm: FakeLLM
) -> None:
    text = INVOICE_TEXT.replace("Total Due: 1,150.00 USD", "Total Due: 1,190.00 USD")
    fake_llm.replies.append(
        invoice_reply(
            total={
                "value": "1,190.00",
                "confidence": 0.95,
                "evidence": {"page": 1, "quote": "Total Due: 1,190.00 USD"},
            },
            currency={
                "value": "USD",
                "confidence": 0.95,
                "evidence": {"page": 1, "quote": "Total Due: 1,190.00 USD"},
            },
        )
    )
    doc_id = add(db_sessionmaker, storage, make_pdf([text]))
    run(db_sessionmaker, storage, doc_id)

    (invoice,) = invoices(db_sessionmaker, doc_id)
    assert invoice.total == Decimal("1190.0000")  # what is printed, even though it's wrong
    (mismatch,) = [i for i in invoice.issues if i.rule_code == "TOTAL_MISMATCH"]
    assert (mismatch.expected, mismatch.actual) == ("1150.00", "1190.00")
    assert mismatch.severity.value == "error"


def test_same_invoice_in_two_documents_is_a_duplicate(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    first = add(db_sessionmaker, storage, sha256="a" * 64)
    second = add(db_sessionmaker, storage, sha256="a" * 64)
    run(db_sessionmaker, storage, first)
    run(db_sessionmaker, storage, second)

    (original,) = invoices(db_sessionmaker, first)
    (copy,) = invoices(db_sessionmaker, second)
    assert "DUPLICATE_INVOICE" not in codes(original)  # processed first: nothing to match
    assert {"DUPLICATE_INVOICE", "DUPLICATE_FILE"} <= codes(copy)
    assert copy.status is InvoiceStatus.NEEDS_REVIEW
    issue = next(i for i in copy.issues if i.rule_code == "DUPLICATE_INVOICE")
    assert issue.details == {"invoice_id": str(original.id), "document_id": str(first)}


def test_rerun_replaces_instead_of_duplicating(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    doc_id = add(db_sessionmaker, storage)
    run(db_sessionmaker, storage, doc_id)
    invoice_stage.extract_and_validate(doc_id, db_sessionmaker, processing.default_llm())
    invoice_stage.extract_and_validate(doc_id, db_sessionmaker, processing.default_llm())

    (invoice,) = invoices(db_sessionmaker, doc_id)
    assert codes(invoice) == {"MISSING_OPTIONAL_FIELD"}  # not reported three times
    with db_sessionmaker() as session:
        count = session.scalars(
            select(ValidationIssue).where(ValidationIssue.invoice_id == invoice.id)
        ).all()
    assert len(count) == 1


def test_line_values_too_precise_for_storage_are_not_rounded(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, fake_llm: FakeLLM
) -> None:
    text = INVOICE_TEXT + "\nScrews 1000 0.0012345 1.23"
    row = "Screws 1000 0.0012345 1.23"
    fake_llm.replies.append(
        invoice_reply(
            line_items=[
                {
                    "description": "Screws",
                    "quantity": "1000",
                    "unit_price": "0.0012345",
                    "amount": "1.23",
                    "confidence": 0.9,
                    "evidence": {"page": 1, "quote": row},
                }
            ]
        )
    )
    doc_id = add(db_sessionmaker, storage, make_pdf([text]))
    run(db_sessionmaker, storage, doc_id)

    (invoice,) = invoices(db_sessionmaker, doc_id)
    (line,) = invoice.line_items
    assert line.unit_price is None
    assert line.raw_values["unit_price"] == "0.0012345"  # the printed value is kept
    assert any(
        i.rule_code == "INVALID_NUMBER" and i.field == "line_items[0].unit_price"
        for i in invoice.issues
    )


# --- spreadsheets --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "file_type"),
    [
        (make_xlsx({"Invoices": INVOICE_ROWS}), FileType.XLSX),
        (make_csv(INVOICE_ROWS), FileType.CSV),
    ],
)
def test_spreadsheet_rows_become_invoices_without_the_llm(
    db_sessionmaker: sessionmaker[Session],
    storage: LocalStorage,
    monkeypatch: pytest.MonkeyPatch,
    data: bytes,
    file_type: FileType,
) -> None:
    monkeypatch.setattr(processing, "default_llm", lambda: None)  # no key configured
    doc_id = add(db_sessionmaker, storage, data, file_type)

    assert run(db_sessionmaker, storage, doc_id) is Outcome.COMPLETED

    found = invoices(db_sessionmaker, doc_id)
    assert [inv.invoice_number for inv in found] == ["INV-2026-0042", "INV-2026-0043"]
    assert [inv.total for inv in found] == [Decimal("1150.0000"), Decimal("99.5000")]
    assert [inv.currency for inv in found] == ["USD", "EUR"]
    assert all(inv.extraction_method is ExtractionMethod.SPREADSHEET for inv in found)
    assert [inv.source_row for inv in found] == [2, 3]
    assert all(inv.evidence["total"]["quote"] for inv in found)


def test_pdf_is_extracted_free_by_the_rules_provider(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    doc_id = add(db_sessionmaker, storage)

    outcome = processing.process_document(
        doc_id, db_sessionmaker, storage=storage, llm=RulesClient()
    )

    assert outcome is Outcome.COMPLETED
    (invoice,) = invoices(db_sessionmaker, doc_id)
    assert invoice.invoice_number == "INV-2026-0042"
    assert invoice.supplier_norm == "acme supplies"
    assert (invoice.subtotal, invoice.tax, invoice.total) == (
        Decimal("1000.0000"),
        Decimal("150.0000"),
        Decimal("1150.0000"),
    )
    assert invoice.currency == "USD"
    assert invoice.extraction_method is ExtractionMethod.RULES
    assert invoice.model_name == RULES_MODEL
    assert invoice.prompt_version is None  # no prompt was involved
    assert invoice.evidence["total"]["quote"] == "Total Due: 1,150.00 USD"
    assert invoice.status is InvoiceStatus.OK
    with db_sessionmaker() as session:
        finished = session.scalars(
            select(ProcessingEvent).where(
                ProcessingEvent.document_id == doc_id,
                ProcessingEvent.message == "extraction finished",
            )
        ).one()
    assert finished.meta["input_tokens"] == 0
    assert "estimated_cost_usd" not in finished.meta  # free


@pytest.mark.parametrize(
    ("text", "kind", "number"),
    [
        # A handwritten challan: only the printed title was readable. Kept, empty, to fill in.
        (
            "A.H. TRADE Chittagong office\nDelivery Challan\n"
            "Goods received in good condition. Receiver signature below.",
            DocumentKind.DELIVERY_CHALLAN,
            None,
        ),
        (
            "A.H. TRADE Chittagong office\nDelivery Challan\nChallan No: DC-101733\n"
            "Goods received in good condition. Receiver signature below.",
            DocumentKind.DELIVERY_CHALLAN,
            "DC-101733",
        ),
    ],
)
def test_a_delivery_challan_is_kept_for_review(
    db_sessionmaker: sessionmaker[Session],
    storage: LocalStorage,
    text: str,
    kind: DocumentKind,
    number: str | None,
) -> None:
    doc_id = add(db_sessionmaker, storage, make_pdf([text]))

    processing.process_document(doc_id, db_sessionmaker, storage=storage, llm=RulesClient())

    (challan,) = invoices(db_sessionmaker, doc_id)
    assert challan.document_kind is kind
    assert challan.invoice_number == number
    assert challan.total is None  # no price was printed, none is expected
    missing = {i.field for i in challan.issues if i.rule_code == "MISSING_REQUIRED_FIELD"}
    assert "total" not in missing
    assert "invoice_date" in missing
    assert challan.status is InvoiceStatus.NEEDS_REVIEW  # date and sender are still missing


def test_a_page_with_nothing_readable_and_no_title_gives_no_invoice(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    letter = "Dear customer,\nThank you for visiting our store today.\nWe hope to see you again."
    doc_id = add(db_sessionmaker, storage, make_pdf([letter]))

    processing.process_document(doc_id, db_sessionmaker, storage=storage, llm=RulesClient())

    assert invoices(db_sessionmaker, doc_id) == []


# --- LLM failures --------------------------------------------------------------------------


def test_pdf_without_llm_fails_clearly(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(processing, "default_llm", lambda: None)
    doc_id = add(db_sessionmaker, storage)

    assert run(db_sessionmaker, storage, doc_id) is Outcome.FAILED
    doc = status(db_sessionmaker, doc_id)
    assert doc.error_code == DocumentErrorCode.LLM_FAILED
    assert doc.error_message.startswith("Extraction needs an LLM and none is configured")
    assert "LLM_PROVIDER=rules" in doc.error_message


def test_refusal_fails_with_the_reason(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, fake_llm: FakeLLM
) -> None:
    fake_llm.replies.append(LLMRefusalError("declined", request_id="req_9"))
    doc_id = add(db_sessionmaker, storage)

    assert run(db_sessionmaker, storage, doc_id) is Outcome.FAILED
    doc = status(db_sessionmaker, doc_id)
    assert doc.error_code == DocumentErrorCode.LLM_FAILED
    assert "refusal" in (doc.error_message or "")
    with db_sessionmaker() as session:
        failed = session.scalars(
            select(ProcessingEvent).where(
                ProcessingEvent.document_id == doc_id,
                ProcessingEvent.message == "processing failed",
            )
        ).one()
    assert failed.meta["reason"] == "refusal"
    assert failed.meta["request_id"] == "req_9"


def test_rate_limit_retries_later_and_resumes_at_extraction(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, fake_llm: FakeLLM
) -> None:
    fake_llm.replies.append(LLMRateLimitError("slow down", retry_after_s=12))
    doc_id = add(db_sessionmaker, storage)

    with pytest.raises(RetryLater) as later:
        run(db_sessionmaker, storage, doc_id)
    assert later.value.countdown == 12
    assert status(db_sessionmaker, doc_id).status is DocumentStatus.EXTRACTING  # not failed

    assert run(db_sessionmaker, storage, doc_id) is Outcome.COMPLETED  # the queue empties
    with db_sessionmaker() as session:
        messages = list(
            session.scalars(
                select(ProcessingEvent.message)
                .where(ProcessingEvent.document_id == doc_id)
                .order_by(ProcessingEvent.id)
            )
        )
    assert messages.count("processing started") == 1  # ingest/OCR did not run again
    assert "resuming at extraction" in messages
    assert len(invoices(db_sessionmaker, doc_id)) == 1


@pytest.fixture
def worker(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage, monkeypatch: pytest.MonkeyPatch
) -> LocalStorage:
    monkeypatch.setattr(db_session, "get_sync_sessionmaker", lambda: db_sessionmaker)
    monkeypatch.setattr(processing, "default_storage", lambda: storage)
    return storage


def test_task_retries_a_rate_limit_then_completes(
    db_sessionmaker: sessionmaker[Session], worker: LocalStorage, fake_llm: FakeLLM
) -> None:
    fake_llm.replies.append(LLMRateLimitError("slow down", retry_after_s=0))
    doc_id = add(db_sessionmaker, worker)

    result = tasks.process_document.apply(args=[str(doc_id)])

    assert result.get() == Outcome.COMPLETED
    assert status(db_sessionmaker, doc_id).status is DocumentStatus.COMPLETED


def test_task_gives_up_after_repeated_rate_limits(
    db_sessionmaker: sessionmaker[Session], worker: LocalStorage, fake_llm: FakeLLM
) -> None:
    fake_llm.replies.extend(LLMRateLimitError("slow down", retry_after_s=0) for _ in range(10))
    doc_id = add(db_sessionmaker, worker)

    result = tasks.process_document.apply(args=[str(doc_id)])

    assert result.get() == Outcome.FAILED
    doc = status(db_sessionmaker, doc_id)
    assert doc.error_code == DocumentErrorCode.LLM_FAILED
    assert doc.error_message == "Extraction failed: the LLM service stayed unavailable"


def test_a_register_is_not_a_duplicate_of_the_pdf_it_lists(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    """The accounting export lists the same invoice as the PDF: cross-verification compares
    them; duplicate detection must not flag the export's row. A second export does count."""
    pdf = add(db_sessionmaker, storage)
    rows = (
        ("Invoice No", "Supplier", "Date", "Amount", "Currency"),
        ("INV-2026-0042", "ACME Supplies Ltd", "2026-11-01", "1150.00", "USD"),
    )
    first = add(db_sessionmaker, storage, make_xlsx({"Register": rows}), FileType.XLSX)
    second = add(db_sessionmaker, storage, make_csv(rows), FileType.CSV)
    for doc_id in (pdf, first, second):
        run(db_sessionmaker, storage, doc_id)

    (export_row,) = invoices(db_sessionmaker, first)
    (again,) = invoices(db_sessionmaker, second)
    assert "DUPLICATE_INVOICE" not in codes(export_row)
    assert "DUPLICATE_INVOICE" in codes(again)
