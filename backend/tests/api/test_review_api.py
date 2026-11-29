"""Documents, invoices, corrections, issues, export, cross-verification, stats: the HTTP API
on the test DB (httpx AsyncClient)."""

import csv
import io
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.enums import (
    CrossVerificationKind,
    DocumentStatus,
    ExtractionMethod,
    FileType,
    InvoiceStatus,
    IssueSeverity,
    MatchOutcome,
    PageMethod,
    UserRole,
)
from app.db.models import (
    Correction,
    CrossVerification,
    CrossVerificationResult,
    Document,
    Invoice,
    LineItem,
    Page,
    ProcessingEvent,
    ValidationIssue,
)
from tests.conftest import RecordingQueue, make_user
from tests.pdf_factory import INVOICE_TEXT, make_pdf

pytestmark = pytest.mark.integration
API = "/api/v1"


async def add_document(
    db: AsyncSession,
    *,
    status: DocumentStatus = DocumentStatus.COMPLETED,
    file_type: FileType = FileType.PDF,
    name: str = "invoice.pdf",
    storage_key: str | None = None,
    error_code: str | None = None,
    pages: int = 1,
) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        original_filename=name,
        storage_key=storage_key or f"x/{uuid.uuid4().hex}.bin",
        sha256=uuid.uuid4().hex * 2,
        mime_type="application/pdf",
        file_type=file_type,
        size_bytes=100,
        status=status,
        error_code=error_code,
        error_message="It failed" if error_code else None,
        page_count=pages,
        pages_done=pages,
    )
    db.add(doc)
    db.add(
        Page(
            document_id=doc.id,
            page_no=1,
            text=INVOICE_TEXT,
            method=PageMethod.TEXT_LAYER,
            sheet_name="Sheet1" if file_type in {FileType.XLSX, FileType.CSV} else None,
        )
    )
    db.add(ProcessingEvent(document_id=doc.id, stage="upload", message="file accepted and stored"))
    await db.commit()
    return doc


async def add_invoice(
    db: AsyncSession,
    document: Document,
    *,
    seq: int = 1,
    number: str = "INV-2026-0042",
    supplier: str = "ACME Supplies Ltd",
    total: str = "1150.00",
    subtotal: str = "1000.00",
    tax: str = "150.00",
    currency: str = "USD",
    invoice_date: date = date(2026, 11, 1),
    status: InvoiceStatus = InvoiceStatus.OK,
    issues: list[dict[str, Any]] | None = None,
    lines: list[tuple[str, str, str]] | None = None,
) -> Invoice:
    invoice = Invoice(
        id=uuid.uuid4(),
        document_id=document.id,
        seq=seq,
        invoice_number=number,
        invoice_number_norm=number.replace("-", "").upper(),
        invoice_date=invoice_date,
        supplier_name=supplier,
        supplier_norm=supplier.lower().removesuffix(" ltd"),
        customer_name="Northwind",
        subtotal=Decimal(subtotal),
        tax=Decimal(tax),
        total=Decimal(total),
        currency=currency,
        raw_values={"total": total},
        extraction_method=ExtractionMethod.LLM,
        status=status,
    )
    for i, (qty, price, amount) in enumerate(lines or [], start=1):
        invoice.line_items.append(
            LineItem(
                line_no=i,
                description=f"item {i}",
                quantity=Decimal(qty),
                unit_price=Decimal(price),
                amount=Decimal(amount),
            )
        )
    db.add(invoice)
    for issue in issues or []:
        db.add(
            ValidationIssue(
                invoice_id=invoice.id,
                rule_code=issue["code"],
                severity=issue.get("severity", IssueSeverity.ERROR),
                field=issue.get("field"),
                message="m",
                expected=issue.get("expected"),
                actual=issue.get("actual"),
            )
        )
    await db.commit()
    return invoice


def as_role(app: FastAPI, user: Any) -> None:
    app.dependency_overrides[get_current_user] = lambda: user


# --- documents -----------------------------------------------------------------------------


async def test_list_documents_with_filters_and_counts(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    done = await add_document(async_db, name="march.pdf")
    await add_invoice(async_db, done)
    await add_invoice(async_db, done, seq=2, number="INV-2", status=InvoiceStatus.NEEDS_REVIEW)
    await add_document(async_db, status=DocumentStatus.FAILED, error_code="CORRUPTED_FILE")
    await add_document(async_db, status=DocumentStatus.NEEDS_REVIEW, name="april.pdf")

    everything = (await db_client.get(f"{API}/documents")).json()
    assert everything["total"] == 3
    by_name = {d["original_filename"]: d for d in everything["items"]}
    assert by_name["march.pdf"]["invoice_count"] == 2
    assert by_name["march.pdf"]["needs_review_count"] == 1
    assert by_name["march.pdf"]["progress"] == 100.0

    failed = (await db_client.get(f"{API}/documents", params={"status": "failed"})).json()
    assert [d["error_code"] for d in failed["items"]] == ["CORRUPTED_FILE"]
    review = (await db_client.get(f"{API}/documents", params={"needs_review": "true"})).json()
    assert [d["original_filename"] for d in review["items"]] == ["april.pdf"]
    named = (await db_client.get(f"{API}/documents", params={"q": "MARCH"})).json()
    assert named["total"] == 1
    paged = (await db_client.get(f"{API}/documents", params={"limit": 1, "offset": 1})).json()
    assert (paged["total"], len(paged["items"]), paged["offset"]) == (3, 1, 1)
    too_big = await db_client.get(f"{API}/documents", params={"limit": 1000})
    assert too_big.status_code == 422


async def test_document_detail_events_results_and_page(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    doc = await add_document(async_db)
    invoice = await add_invoice(async_db, doc, lines=[("10", "24.50", "245.00")])

    detail = await db_client.get(f"{API}/documents/{doc.id}")
    assert detail.status_code == 200 and detail.json()["status"] == "completed"
    events = (await db_client.get(f"{API}/documents/{doc.id}/events")).json()
    assert [e["message"] for e in events] == ["file accepted and stored"]
    later = await db_client.get(
        f"{API}/documents/{doc.id}/events", params={"after_id": events[0]["id"]}
    )
    assert later.json() == []
    results = (await db_client.get(f"{API}/documents/{doc.id}/results")).json()
    (out,) = results["invoices"]
    assert out["id"] == str(invoice.id)
    assert out["total"] == "1150.00"  # money is a string, never a float
    assert out["line_items"][0]["amount"] == "245.00"
    page = (await db_client.get(f"{API}/documents/{doc.id}/pages/1")).json()
    assert page["text"] == INVOICE_TEXT and page["has_image"] is True
    assert (await db_client.get(f"{API}/documents/{doc.id}/pages/9")).status_code == 404
    assert (await db_client.get(f"{API}/documents/{uuid.uuid4()}")).status_code == 404


async def test_page_image_preview(
    db_client: AsyncClient, async_db: AsyncSession, app: FastAPI
) -> None:
    stored = app.state.storage.save(
        io.BytesIO(make_pdf([INVOICE_TEXT])), extension="pdf", max_bytes=10**7
    )
    doc = await add_document(async_db, storage_key=stored.key)
    sheet = await add_document(async_db, file_type=FileType.XLSX, name="r.xlsx")

    image = await db_client.get(f"{API}/documents/{doc.id}/pages/1/image")
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    assert image.content.startswith(b"\x89PNG")
    assert (await db_client.get(f"{API}/documents/{sheet.id}/pages/1/image")).status_code == 404
    assert (await db_client.get(f"{API}/documents/{doc.id}/pages/2/image")).status_code == 404


async def test_reprocess(
    db_client: AsyncClient, async_db: AsyncSession, queue: RecordingQueue
) -> None:
    busy = await add_document(async_db, status=DocumentStatus.OCR)
    done = await add_document(async_db)

    conflict = await db_client.post(f"{API}/documents/{busy.id}/reprocess")
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "NOT_REPROCESSABLE"

    again = await db_client.post(f"{API}/documents/{done.id}/reprocess")
    assert again.status_code == 202 and again.json()["status"] == "queued"
    assert queue.enqueued == [done.id]

    await async_db.refresh(done)
    done.status = DocumentStatus.COMPLETED
    await async_db.commit()
    resume = await db_client.post(
        f"{API}/documents/{done.id}/reprocess", json={"from_stage": "extract"}
    )
    assert resume.json()["status"] == "extracting"  # the worker skips reading the file


async def test_reprocess_keeps_manual_corrections_unless_forced(
    db_client: AsyncClient, async_db: AsyncSession, api_user: Any
) -> None:
    doc = await add_document(async_db)
    invoice = await add_invoice(async_db, doc)
    async_db.add(
        Correction(
            invoice_id=invoice.id,
            field_path="total",
            old_value="1",
            new_value="2",
            user_id=api_user.id,
            invoice_version=2,
        )
    )
    await async_db.commit()

    refused = await db_client.post(f"{API}/documents/{doc.id}/reprocess")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "HAS_CORRECTIONS"
    forced = await db_client.post(f"{API}/documents/{doc.id}/reprocess", json={"force": True})
    assert forced.status_code == 202


async def test_reprocess_failed_in_bulk(
    db_client: AsyncClient, async_db: AsyncSession, queue: RecordingQueue
) -> None:
    ocr = await add_document(async_db, status=DocumentStatus.FAILED, error_code="OCR_FAILED")
    llm = await add_document(async_db, status=DocumentStatus.FAILED, error_code="LLM_FAILED")
    await add_document(async_db)

    only_llm = await db_client.post(
        f"{API}/jobs/reprocess-failed", json={"error_code": "LLM_FAILED"}
    )
    assert only_llm.json()["document_ids"] == [str(llm.id)]
    rest = await db_client.post(f"{API}/jobs/reprocess-failed")
    assert rest.json()["document_ids"] == [str(ocr.id)]
    assert set(queue.enqueued) == {llm.id, ocr.id}


async def test_viewers_read_but_cannot_change(
    db_client: AsyncClient, async_db: AsyncSession, app: FastAPI
) -> None:
    doc = await add_document(async_db)
    invoice = await add_invoice(async_db, doc)
    as_role(app, await make_user(async_db, UserRole.VIEWER))

    assert (await db_client.get(f"{API}/invoices/{invoice.id}")).status_code == 200
    patch = await db_client.patch(
        f"{API}/invoices/{invoice.id}", json={"changes": {"total": "1"}}, headers={"If-Match": "1"}
    )
    assert patch.status_code == 403
    assert (await db_client.post(f"{API}/documents/{doc.id}/reprocess")).status_code == 403
    assert (await db_client.delete(f"{API}/documents/{doc.id}")).status_code == 403


async def test_delete_document_cascades_and_removes_stored_file(
    db_client: AsyncClient, async_db: AsyncSession, app: FastAPI, api_user: Any
) -> None:
    stored = app.state.storage.save(
        io.BytesIO(make_pdf([INVOICE_TEXT])), extension="pdf", max_bytes=10**7
    )
    doc = await add_document(async_db, storage_key=stored.key)
    other = await add_document(async_db, name="keep.pdf")
    invoice = await add_invoice(
        async_db,
        doc,
        lines=[("2", "50.00", "100.00")],
        issues=[{"code": "TOTAL_MISMATCH", "field": "total"}],
    )
    async_db.add(
        Correction(
            invoice_id=invoice.id,
            field_path="total",
            old_value="100.00",
            new_value="110.00",
            user_id=api_user.id,
            invoice_version=2,
        )
    )
    cv = CrossVerification(
        id=uuid.uuid4(),
        left_document_id=doc.id,
        right_document_id=other.id,
        kind=CrossVerificationKind.PDF_PDF,
    )
    async_db.add(cv)
    async_db.add(
        CrossVerificationResult(
            cross_verification_id=cv.id,
            position=1,
            left_invoice_id=invoice.id,
            outcome=MatchOutcome.MISSING_RIGHT,
        )
    )
    await async_db.commit()
    doc_id, other_id, invoice_id, cv_id = doc.id, other.id, invoice.id, cv.id
    assert app.state.storage.exists(stored.key)

    response = await db_client.delete(f"{API}/documents/{doc_id}")

    assert response.status_code == 204
    assert response.content == b""
    assert not app.state.storage.exists(stored.key)
    assert (await db_client.get(f"{API}/documents/{doc_id}")).status_code == 404

    async_db.expire_all()
    assert await async_db.get(Document, doc_id) is None
    assert await async_db.get(Document, other_id) is not None
    assert await async_db.scalar(select(Page.id).where(Page.document_id == doc_id)) is None
    assert (
        await async_db.scalar(
            select(ProcessingEvent.id).where(ProcessingEvent.document_id == doc_id)
        )
        is None
    )
    assert await async_db.get(Invoice, invoice_id) is None
    assert (
        await async_db.scalar(select(LineItem.id).where(LineItem.invoice_id == invoice_id)) is None
    )
    assert (
        await async_db.scalar(
            select(ValidationIssue.id).where(ValidationIssue.invoice_id == invoice_id)
        )
        is None
    )
    assert (
        await async_db.scalar(select(Correction.id).where(Correction.invoice_id == invoice_id))
        is None
    )
    assert await async_db.get(CrossVerification, cv_id) is None
    assert (
        await async_db.scalar(
            select(CrossVerificationResult.id).where(
                CrossVerificationResult.cross_verification_id == cv_id
            )
        )
        is None
    )


async def test_delete_document_not_found_and_missing_file(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    missing = await db_client.delete(f"{API}/documents/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"

    # A DB row whose file is already absent from disk still deletes cleanly.
    doc = await add_document(async_db, name="ghost.pdf")
    deleted = await db_client.delete(f"{API}/documents/{doc.id}")
    assert deleted.status_code == 204
    assert (await db_client.get(f"{API}/documents/{doc.id}")).status_code == 404


# --- invoices ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({}, {"INV-1", "INV-2", "X-77"}),
        ({"supplier": "Acme Suplies"}, {"INV-1", "INV-2"}),  # typo: trigram match
        ({"supplier": "globex"}, {"X-77"}),
        ({"number": "inv 2"}, {"INV-2"}),
        ({"q": "globex"}, {"X-77"}),
        ({"date_from": "2026-11-02"}, {"INV-2", "X-77"}),
        ({"date_to": "2026-11-01"}, {"INV-1"}),
        ({"amount_min": "500"}, {"INV-1", "X-77"}),
        ({"amount_max": "500"}, {"INV-2"}),
        ({"currency": "bdt"}, {"X-77"}),
        ({"status": "needs_review"}, {"INV-2"}),
        ({"rule_code": "TOTAL_MISMATCH"}, {"INV-2"}),
    ],
)
async def test_invoice_filters(
    db_client: AsyncClient, async_db: AsyncSession, params: dict[str, str], expected: set[str]
) -> None:
    doc = await add_document(async_db)
    await add_invoice(async_db, doc, number="INV-1")
    await add_invoice(
        async_db,
        doc,
        seq=2,
        number="INV-2",
        total="115.00",
        subtotal="100",
        tax="15",
        invoice_date=date(2026, 11, 3),
        status=InvoiceStatus.NEEDS_REVIEW,
        issues=[{"code": "TOTAL_MISMATCH", "field": "total"}],
    )
    await add_invoice(
        async_db,
        doc,
        seq=3,
        number="X-77",
        supplier="Globex Trading",
        total="1,00,000".replace(",", ""),
        currency="BDT",
        invoice_date=date(2026, 11, 5),
    )
    response = await db_client.get(f"{API}/invoices", params=params)
    assert response.status_code == 200, response.text
    assert {i["invoice_number"] for i in response.json()["items"]} == expected


async def test_invoice_sort_and_bad_sort(db_client: AsyncClient, async_db: AsyncSession) -> None:
    doc = await add_document(async_db)
    await add_invoice(async_db, doc, number="A", total="10")
    await add_invoice(async_db, doc, seq=2, number="B", total="30")
    totals = await db_client.get(f"{API}/invoices", params={"sort": "-total"})
    assert [i["invoice_number"] for i in totals.json()["items"]] == ["B", "A"]
    bad = await db_client.get(f"{API}/invoices", params={"sort": "password_hash"})
    assert bad.status_code == 422


# --- corrections ---------------------------------------------------------------------------


async def test_patch_needs_the_current_version(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    invoice = await add_invoice(async_db, await add_document(async_db))
    url = f"{API}/invoices/{invoice.id}"

    detail = await db_client.get(url)
    assert detail.headers["etag"] == '"1"'
    missing = await db_client.patch(url, json={"changes": {"total": "1150.00"}})
    assert missing.status_code == 428
    stale = await db_client.patch(url, json={"changes": {"tax": "1"}}, headers={"If-Match": "7"})
    assert stale.status_code == 412
    assert stale.json()["error"]["details"] == {"current_version": 1, "your_version": 7}


async def test_patch_rejects_unusable_values_all_or_nothing(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    invoice = await add_invoice(async_db, await add_document(async_db))
    response = await db_client.patch(
        f"{API}/invoices/{invoice.id}",
        json={
            "changes": {
                "total": "1,150.00",
                "invoice_date": "14/03/2026",
                "currency": "XYZ",
                "password_hash": "x",
                "line_items[5].amount": "1",
                "customer_name": "Fine Name",
            }
        },
        headers={"If-Match": "1"},
    )
    assert response.status_code == 422
    fields = response.json()["error"]["details"]["fields"]
    assert set(fields) == {
        "total",
        "invoice_date",
        "currency",
        "password_hash",
        "line_items[5].amount",
    }
    await async_db.refresh(invoice)
    assert invoice.customer_name == "Northwind"  # nothing applied
    assert invoice.version == 1


async def test_correction_is_audited_revalidated_and_reviewed(
    db_client: AsyncClient, async_db: AsyncSession, api_user: Any
) -> None:
    doc = await add_document(async_db, status=DocumentStatus.NEEDS_REVIEW)
    invoice = await add_invoice(
        async_db,
        doc,
        total="1190.00",
        status=InvoiceStatus.NEEDS_REVIEW,
        issues=[
            {
                "code": "TOTAL_MISMATCH",
                "field": "total",
                "expected": "1150.00",
                "actual": "1190.00",
            },
            {"code": "LOW_CONFIDENCE", "field": "total", "severity": IssueSeverity.WARNING},
        ],
    )

    response = await db_client.patch(
        f"{API}/invoices/{invoice.id}",
        json={"changes": {"total": "1150.00"}, "reason": "Typo in the scan"},
        headers={"If-Match": '"1"'},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert response.headers["etag"] == '"2"'
    assert body["version"] == 2
    assert body["total"] == "1150.00"
    assert body["raw_values"]["total"] == "1190.00"  # what was printed stays visible
    assert body["status"] == "reviewed"
    open_issues = [i for i in body["issues"] if not i["resolved"]]
    assert open_issues == []  # mismatch gone, low confidence settled by the correction
    trail = (await db_client.get(f"{API}/invoices/{invoice.id}/corrections")).json()
    assert [(c["field_path"], c["old_value"], c["new_value"]) for c in trail] == [
        ("total", "1190.00", "1150.00"),
        ("status", "needs_review", "reviewed"),
    ]
    assert trail[0]["reason"] == "Typo in the scan"
    assert trail[0]["user_id"] == str(api_user.id)
    document = (await db_client.get(f"{API}/documents/{doc.id}")).json()
    assert document["status"] == "completed"  # nothing left to review in it


async def test_a_wrong_correction_raises_a_new_issue(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    invoice = await add_invoice(async_db, await add_document(async_db))
    response = await db_client.patch(
        f"{API}/invoices/{invoice.id}",
        json={"changes": {"tax": "200.00"}},
        headers={"If-Match": "1"},
    )
    body = response.json()
    (issue,) = [i for i in body["issues"] if not i["resolved"]]
    assert (issue["rule_code"], issue["expected"], issue["actual"]) == (
        "TOTAL_MISMATCH",
        "1200.00",
        "1150.00",
    )
    assert body["status"] == "needs_review"


async def test_correct_a_line_item_and_reject(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    invoice = await add_invoice(
        async_db, await add_document(async_db), lines=[("10", "24.50", "254.00")]
    )
    response = await db_client.patch(
        f"{API}/invoices/{invoice.id}",
        json={"changes": {"line_items[0].amount": "245.00"}, "status": "rejected"},
        headers={"If-Match": "1"},
    )
    body = response.json()
    assert body["line_items"][0]["amount"] == "245.00"
    assert body["status"] == "rejected"
    nothing = await db_client.patch(
        f"{API}/invoices/{invoice.id}",
        json={"changes": {"line_items[0].amount": "245.00"}},
        headers={"If-Match": "2"},
    )
    assert nothing.status_code == 422  # same value: nothing to change


async def test_renaming_the_number_updates_the_search_keys(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    invoice = await add_invoice(async_db, await add_document(async_db))
    await db_client.patch(
        f"{API}/invoices/{invoice.id}",
        json={"changes": {"invoice_number": "INV/2026/9999"}},
        headers={"If-Match": "1"},
    )
    found = await db_client.get(f"{API}/invoices", params={"number": "20269999"})
    assert [i["id"] for i in found.json()["items"]] == [str(invoice.id)]


async def test_patch_accepts_dd_mm_yyyy_date(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    invoice = await add_invoice(async_db, await add_document(async_db))
    response = await db_client.patch(
        f"{API}/invoices/{invoice.id}",
        json={"changes": {"invoice_date": "15-06-2026"}},
        headers={"If-Match": "1"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["invoice_date"] == "2026-06-15"


# --- issues --------------------------------------------------------------------------------


async def test_resolving_the_last_blocking_issue_marks_the_invoice_reviewed(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    doc = await add_document(async_db, status=DocumentStatus.NEEDS_REVIEW)
    invoice = await add_invoice(
        async_db,
        doc,
        status=InvoiceStatus.NEEDS_REVIEW,
        issues=[
            {"code": "POSSIBLE_DUPLICATE", "severity": IssueSeverity.WARNING},
            {"code": "MISSING_OPTIONAL_FIELD", "field": "tax", "severity": IssueSeverity.INFO},
        ],
    )
    issue_id = await async_db.scalar(
        select(ValidationIssue.id).where(ValidationIssue.rule_code == "POSSIBLE_DUPLICATE")
    )

    resolved = await db_client.post(
        f"{API}/validation-issues/{issue_id}/resolve", json={"note": "Different order"}
    )

    assert resolved.status_code == 200
    assert resolved.json()["resolved"] is True
    assert resolved.json()["details"]["note"] == "Different order"
    detail = (await db_client.get(f"{API}/invoices/{invoice.id}")).json()
    assert (detail["status"], detail["version"]) == ("reviewed", 2)
    assert (await db_client.get(f"{API}/documents/{doc.id}")).json()["status"] == "completed"
    unknown = await db_client.post(f"{API}/validation-issues/{uuid.uuid4()}/resolve")
    assert unknown.status_code == 404


# --- export, cross-verification, stats, readiness -----------------------------------------


async def test_csv_export_filters_and_blocks_formula_injection(
    db_client: AsyncClient, async_db: AsyncSession
) -> None:
    doc = await add_document(async_db)
    await add_invoice(async_db, doc, supplier='=HYPERLINK("http://evil")', total="-150.00")
    await add_invoice(async_db, doc, seq=2, number="OTHER", currency="EUR")

    response = await db_client.get(f"{API}/export/invoices.csv", params={"currency": "USD"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert len(rows) == 1
    assert rows[0]["supplier_name"].startswith("'=")  # not run as a formula
    assert rows[0]["invoice_date"] == "01-11-2026"
    assert rows[0]["total"] == "-150.00"  # numbers are not mangled
    assert rows[0]["status"] == "ok"


async def test_cross_verification_api(
    db_client: AsyncClient, async_db: AsyncSession, queue: RecordingQueue
) -> None:
    left = await add_document(async_db)
    right = await add_document(async_db, file_type=FileType.XLSX, name="r.xlsx")
    busy = await add_document(async_db, status=DocumentStatus.EXTRACTING)
    a = await add_invoice(async_db, left)
    b = await add_invoice(async_db, right, total="1150.50")

    same = await db_client.post(
        f"{API}/cross-verifications",
        json={"left_document_id": str(left.id), "right_document_id": str(left.id)},
    )
    assert same.status_code == 422
    not_ready = await db_client.post(
        f"{API}/cross-verifications",
        json={"left_document_id": str(left.id), "right_document_id": str(busy.id)},
    )
    assert not_ready.status_code == 409
    created = await db_client.post(
        f"{API}/cross-verifications",
        json={"left_document_id": str(left.id), "right_document_id": str(right.id)},
    )
    assert created.status_code == 202, created.text
    cv_id = uuid.UUID(created.json()["id"])
    assert created.json()["kind"] == "pdf_excel" and created.json()["status"] == "pending"
    assert queue.cross_verifications == [cv_id]

    cv = await async_db.get(CrossVerification, cv_id)
    assert cv is not None
    async_db.add(
        CrossVerificationResult(
            cross_verification_id=cv_id,
            position=1,
            left_invoice_id=a.id,
            right_invoice_id=b.id,
            outcome=MatchOutcome.MISMATCHED,
            diffs=[{"field": "total", "left": "1150.00", "right": "1150.50", "delta": "0.50"}],
        )
    )
    await async_db.commit()
    result = (await db_client.get(f"{API}/cross-verifications/{cv_id}")).json()
    (pair,) = result["results"]
    assert pair["left_invoice"]["id"] == str(a.id) and pair["right_invoice"]["id"] == str(b.id)
    assert pair["diffs"][0]["delta"] == "0.50"
    assert (await db_client.get(f"{API}/cross-verifications/{uuid.uuid4()}")).status_code == 404


async def test_stats(db_client: AsyncClient, async_db: AsyncSession) -> None:
    doc = await add_document(async_db)
    await add_invoice(async_db, doc, issues=[{"code": "TOTAL_MISMATCH"}])
    await add_document(async_db, status=DocumentStatus.FAILED, error_code="OCR_FAILED")
    async_db.add(
        ProcessingEvent(
            document_id=doc.id,
            stage="pipeline",
            message="processing completed",
            meta={"duration_ms": 1200.5},
        )
    )
    await async_db.commit()

    stats = (await db_client.get(f"{API}/stats")).json()

    assert stats["documents"]["total"] == 2
    assert stats["documents"]["by_status"] == {"completed": 1, "failed": 1}
    assert stats["invoices"]["by_status"] == {"ok": 1}
    assert stats["open_issues_by_rule"] == {"TOTAL_MISMATCH": 1}
    assert stats["success_rate"] == 0.5
    assert stats["processing_ms"]["avg"] == 1200.5


async def test_readiness(db_client: AsyncClient) -> None:
    response = await db_client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok", "redis": "ok"}}


async def test_everything_needs_a_login(anon_client: AsyncClient) -> None:
    for path in ["/documents", "/invoices", "/stats", "/export/invoices.csv"]:
        assert (await anon_client.get(f"{API}{path}")).status_code == 401, path
    assert (await anon_client.delete(f"{API}/documents/{uuid.uuid4()}")).status_code == 401
