"""PDF ingestion: text layer, scanned-page detection, rendering, broken/encrypted files."""

from collections.abc import Callable
from pathlib import Path

import pytest

from app.db.enums import DocumentErrorCode, PageMethod
from app.pipeline.ingest import pdf as pdf_module
from app.pipeline.ingest.errors import CorruptedFileError, EncryptedPdfError
from app.pipeline.ingest.pdf import MAX_RENDER_PIXELS, OcrReason, PdfFile, ocr_reason
from tests.pdf_factory import INVOICE_TEXT, ScanPage, encrypt_pdf, make_pdf

WritePdf = Callable[[bytes], Path]

STAMP = "Scanned by OfficeJet 4200 on 2026-11-27 page 1 of 1"  # > 30 letters/digits


@pytest.fixture
def write_pdf(tmp_path: Path) -> WritePdf:
    def write(data: bytes, name: str = "doc.pdf") -> Path:
        path = tmp_path / name
        path.write_bytes(data)
        return path

    return write


def test_digital_pdf_text_layer(write_pdf: WritePdf) -> None:
    path = write_pdf(make_pdf([INVOICE_TEXT, "Page two: terms and conditions apply here"]))

    with PdfFile(path) as pdf:
        assert pdf.page_count == 2
        pages = list(pdf.pages())

    assert [p.page_no for p in pages] == [1, 2]
    first = pages[0]
    assert first.method is PageMethod.TEXT_LAYER
    assert first.needs_ocr is False
    assert first.confidence is None
    assert first.preprocess == {}
    # Exact text, one line per line, no CR / trailing spaces (values are never altered).
    assert first.text.splitlines() == INVOICE_TEXT.splitlines()
    assert "Total Due: 1,150.00 USD" in first.text


@pytest.mark.parametrize(
    ("page", "reason"),
    [
        pytest.param("", OcrReason.LITTLE_TEXT, id="blank page"),
        pytest.param("Page 1", OcrReason.LITTLE_TEXT, id="header only"),
        pytest.param(ScanPage(), OcrReason.LITTLE_TEXT, id="image only scan"),
        pytest.param(ScanPage(stamp=STAMP), OcrReason.MOSTLY_IMAGE, id="scan with stamp"),
    ],
)
def test_scanned_or_empty_pages_need_ocr(
    write_pdf: WritePdf, page: str | ScanPage, reason: OcrReason
) -> None:
    with PdfFile(write_pdf(make_pdf([page]))) as pdf:
        (result,) = pdf.pages()

    assert result.needs_ocr is True
    assert result.preprocess == {"ocr_reason": reason}


def test_text_page_with_small_logo_keeps_text_layer(write_pdf: WritePdf) -> None:
    page = ScanPage(stamp=INVOICE_TEXT.replace("\n", " "), image_fraction=0.2)  # ~4% of page

    with PdfFile(write_pdf(make_pdf([page]))) as pdf:
        (result,) = pdf.pages()

    assert result.needs_ocr is False


@pytest.mark.parametrize(
    ("text", "coverage", "expected"),
    [
        ("x" * 29, 0.0, OcrReason.LITTLE_TEXT),
        ("x" * 30, 0.0, None),
        ("- - - | | | . . . " * 10, 0.0, OcrReason.LITTLE_TEXT),  # long but no letters
        ("x" * 40 + "�" * 10, 0.0, OcrReason.GARBLED_TEXT),  # 20% unmappable glyphs
        ("x" * 40 + "" * 10, 0.0, OcrReason.GARBLED_TEXT),  # private-use glyphs
        ("x" * 95 + "�" * 5, 0.0, None),  # 5%: tolerated
        ("x" * 100, 0.9, OcrReason.MOSTLY_IMAGE),
        ("x" * 200, 0.9, None),  # scanner-OCR'd PDF: image + full invisible text layer
        ("x" * 100, 0.4, None),
    ],
)
def test_ocr_reason(text: str, coverage: float, expected: str | None) -> None:
    assert ocr_reason(text, coverage) == expected


# --- broken and protected files --------------------------------------------------------


def test_password_protected_pdf_is_rejected(write_pdf: WritePdf) -> None:
    path = write_pdf(encrypt_pdf(make_pdf([INVOICE_TEXT]), user_password="secret"))

    with pytest.raises(EncryptedPdfError) as info:
        PdfFile(path)

    assert info.value.code is DocumentErrorCode.ENCRYPTED_PDF
    assert info.value.message == "The PDF is password-protected"


def test_owner_password_only_pdf_opens(write_pdf: WritePdf) -> None:
    """Encrypted for permissions only (no open password): readers open it, so do we."""
    path = write_pdf(encrypt_pdf(make_pdf([INVOICE_TEXT]), user_password=""))

    with PdfFile(path) as pdf:
        (result,) = pdf.pages()

    assert "INV-2026-0042" in result.text


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"", id="zero bytes"),
        pytest.param(make_pdf([INVOICE_TEXT])[:200], id="truncated"),
        pytest.param(b"%PDF-1.7\n" + b"\x00garbage" * 100, id="garbage after header"),
    ],
)
def test_corrupted_pdf_is_rejected(write_pdf: WritePdf, data: bytes) -> None:
    with pytest.raises(CorruptedFileError) as info:
        PdfFile(write_pdf(data))

    assert info.value.code is DocumentErrorCode.CORRUPTED_FILE


def test_pdf_without_pages_is_rejected(write_pdf: WritePdf) -> None:
    with pytest.raises(CorruptedFileError):
        PdfFile(write_pdf(make_pdf([])))


def test_error_messages_never_include_document_content(write_pdf: WritePdf) -> None:
    with pytest.raises(CorruptedFileError) as info:
        PdfFile(write_pdf(b"%PDF-1.7 SECRET-CUSTOMER-NAME"))

    assert "SECRET" not in info.value.message
    assert info.value.__cause__ is None and info.value.__suppress_context__


# --- rendering for OCR -----------------------------------------------------------------


def test_render_page_at_300_dpi(write_pdf: WritePdf) -> None:
    with PdfFile(write_pdf(make_pdf([INVOICE_TEXT, ScanPage()]))) as pdf:
        image = pdf.render(2)

    assert image.page_no == 2
    assert image.dpi == 300
    assert image.width == 2550  # 8.5 in x 300 dpi
    assert abs(image.height - 3300) <= 1  # 11 in x 300 dpi (PDFium may round up)
    assert len(image.pixels) == image.width * image.height  # 1 byte/pixel, no row padding
    # The scan page is the mid-gray test image.
    middle = image.pixels[(image.height // 2) * image.width + image.width // 2]
    assert 0x70 <= middle <= 0x90


def test_render_of_text_page_is_mostly_white(write_pdf: WritePdf) -> None:
    with PdfFile(write_pdf(make_pdf([INVOICE_TEXT]))) as pdf:
        image = pdf.render(1, dpi=72)

    assert sum(image.pixels) / len(image.pixels) > 240


def test_render_caps_huge_pages(write_pdf: WritePdf) -> None:
    """A page claiming to be 100 x 100 inches must not allocate 900 MP at 300 dpi."""
    path = write_pdf(make_pdf([ScanPage()], size=(7200, 7200)))

    with PdfFile(path) as pdf:
        image = pdf.render(1)

    assert image.width * image.height <= MAX_RENDER_PIXELS * 1.01
    assert image.dpi < 300


@pytest.mark.parametrize("page_no", [0, 2, -1])
def test_render_rejects_page_out_of_range(write_pdf: WritePdf, page_no: int) -> None:
    with PdfFile(write_pdf(make_pdf([INVOICE_TEXT]))) as pdf, pytest.raises(ValueError):
        pdf.render(page_no)


def test_packed_rows_strips_stride_padding() -> None:
    buffer = bytes([1, 2, 3, 0, 4, 5, 6, 0])  # width 3, stride 4

    assert pdf_module._packed_rows(buffer, width=3, height=2, stride=4) == bytes([1, 2, 3, 4, 5, 6])
