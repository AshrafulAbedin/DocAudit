"""Cross-verification worker job on real pipeline output (PDF vs Excel register)."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.enums import (
    CrossVerificationKind,
    CrossVerificationStatus,
    FileType,
    MatchMethod,
    MatchOutcome,
)
from app.db.models import CrossVerification, CrossVerificationResult
from app.services import crossverify
from app.services.storage import LocalStorage
from tests.integration.test_extraction import add, run
from tests.sheet_factory import make_xlsx

pytestmark = pytest.mark.integration

REGISTER = (
    ("Invoice No", "Vendor", "Date", "Amount", "Currency"),
    ("INV-2026-0042", "ACME Supplies Ltd", "2026-11-01", "1150.50", "USD"),  # 0.50 off
    ("INV-2026-0099", "Globex", "2026-11-02", "10", "USD"),  # not in the PDF
)


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path / "storage")


def test_pdf_against_excel_register(
    db_sessionmaker: sessionmaker[Session], storage: LocalStorage
) -> None:
    pdf = add(db_sessionmaker, storage)
    sheet = add(db_sessionmaker, storage, make_xlsx({"Register": REGISTER}), FileType.XLSX)
    run(db_sessionmaker, storage, pdf)
    run(db_sessionmaker, storage, sheet)
    cv_id = uuid.uuid4()
    with db_sessionmaker() as session:
        session.add(
            CrossVerification(
                id=cv_id,
                left_document_id=pdf,
                right_document_id=sheet,
                kind=crossverify.kind_of(FileType.PDF, FileType.XLSX),
            )
        )
        session.commit()

    assert crossverify.run(cv_id, db_sessionmaker)
    assert crossverify.run(cv_id, db_sessionmaker)  # idempotent: results replaced

    with db_sessionmaker() as session:
        cv = session.get(CrossVerification, cv_id)
        assert cv is not None
        results = list(
            session.scalars(
                select(CrossVerificationResult)
                .where(CrossVerificationResult.cross_verification_id == cv_id)
                .order_by(CrossVerificationResult.position)
            )
        )
    assert cv.kind is CrossVerificationKind.PDF_EXCEL
    assert cv.status is CrossVerificationStatus.COMPLETED
    assert cv.summary["mismatched"] == 1 and cv.summary["missing_left"] == 1
    assert [(r.outcome, r.match_method) for r in results] == [
        (MatchOutcome.MISMATCHED, MatchMethod.EXACT_KEY),
        (MatchOutcome.MISSING_LEFT, None),
    ]
    assert results[0].diffs == [
        {"field": "total", "left": "1150.00", "right": "1150.50", "delta": "0.50"}
    ]


def test_missing_row_is_a_no_op(db_sessionmaker: sessionmaker[Session]) -> None:
    assert crossverify.run(uuid.uuid4(), db_sessionmaker) is False


@pytest.mark.parametrize(
    ("left", "right", "kind"),
    [
        (FileType.PDF, FileType.IMAGE, CrossVerificationKind.PDF_PDF),
        (FileType.TIFF, FileType.CSV, CrossVerificationKind.PDF_EXCEL),
        (FileType.XLS, FileType.PDF, CrossVerificationKind.PDF_EXCEL),
        (FileType.XLSX, FileType.CSV, CrossVerificationKind.EXCEL_EXCEL),
    ],
)
def test_kind(left: FileType, right: FileType, kind: CrossVerificationKind) -> None:
    assert crossverify.kind_of(left, right) is kind
