"""PDF ingestion with pypdfium2 (Google's PDFium, Apache-2.0/BSD).

PyMuPDF was the first choice in BUILD_GUIDE but is AGPL-3.0, which conflicts with this
repo's MIT licence once the app is distributed or hosted.

Per page: read the text layer; if it is missing or unusable, flag the page `needs_ocr`.
Scanned pages are rendered on demand (`PdfFile.render`) rather than all up front, so a
1000-page scan never holds 1000 bitmaps in memory.

Usage:
    with PdfFile(path) as pdf:
        for page in pdf.pages(): ...
        image = pdf.render(page_no)        # for OCR
"""

import math
from collections.abc import Iterator
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Any, Self

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from app.db.enums import PageMethod
from app.pipeline.ingest.errors import CorruptedFileError, EncryptedPdfError
from app.pipeline.ingest.result import PageImage, PageResult
from app.pipeline.ingest.text import clean_text, unreadable_char_ratio, usable_char_count
from app.pipeline.ocr.limits import MAX_OCR_PIXELS

# A page needs OCR when its text layer has fewer letters/digits than this...
MIN_TEXT_CHARS = 30
# ...or when this share of its characters can't be mapped to Unicode (garbled font)...
MAX_UNREADABLE_RATIO = 0.10
# ...or when it is mostly one big image with only a little text on top (a scanner stamp
# like "Page 1 of 3 - scanned 2026-11-27" on an otherwise image-only page).
SCAN_IMAGE_COVERAGE = 0.5
SCAN_MAX_TEXT_CHARS = 200

OCR_DPI = 300
POINTS_PER_INCH = 72
# A page declaring a huge size is rendered at a lower dpi instead of exhausting memory.
MAX_RENDER_PIXELS = MAX_OCR_PIXELS

_PASSWORD_ERRORS = frozenset({pdfium_c.FPDF_ERR_PASSWORD, pdfium_c.FPDF_ERR_SECURITY})


class OcrReason(StrEnum):
    LITTLE_TEXT = "little_text"
    GARBLED_TEXT = "garbled_text"
    MOSTLY_IMAGE = "mostly_image"
    PAGE_UNREADABLE = "page_unreadable"


def ocr_reason(text: str, image_coverage: float) -> str | None:
    """Why a page's text layer should be replaced by OCR, or None if it is good enough."""
    usable = usable_char_count(text)
    if usable < MIN_TEXT_CHARS:
        return OcrReason.LITTLE_TEXT
    if unreadable_char_ratio(text) > MAX_UNREADABLE_RATIO:
        return OcrReason.GARBLED_TEXT
    if image_coverage >= SCAN_IMAGE_COVERAGE and usable < SCAN_MAX_TEXT_CHARS:
        return OcrReason.MOSTLY_IMAGE
    return None


class PdfFile:
    """An open PDF. Raises `EncryptedPdfError` / `CorruptedFileError` on open."""

    def __init__(self, path: Path) -> None:
        try:
            self._pdf: Any = pdfium.PdfDocument(path)
        except pdfium.PdfiumError as exc:
            if exc.err_code in _PASSWORD_ERRORS:
                raise EncryptedPdfError from None
            raise CorruptedFileError("The PDF is damaged and could not be read") from None
        self.page_count: int = len(self._pdf)
        if self.page_count == 0:
            self.close()
            raise CorruptedFileError("The PDF has no pages")

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._pdf.close()

    def pages(self) -> Iterator[PageResult]:
        """Text-layer result for every page, in order, one page in memory at a time."""
        for index in range(self.page_count):
            yield self._read_page(index)

    def render(self, page_no: int, dpi: float = OCR_DPI) -> PageImage:
        """Rasterise one page (1-based) in grayscale for OCR.

        Raises `CorruptedFileError` if PDFium can't load or draw that page.
        """
        try:
            return self._render(page_no, dpi)
        except pdfium.PdfiumError:
            raise CorruptedFileError(f"Page {page_no} of the PDF could not be rendered") from None

    def _render(self, page_no: int, dpi: float) -> PageImage:
        page = self._load_page(page_no)
        try:
            width_pt, height_pt = page.get_size()
            dpi = _capped_dpi(width_pt, height_pt, dpi)
            bitmap = page.render(
                scale=dpi / POINTS_PER_INCH,
                grayscale=True,
                force_bitmap_format=pdfium_c.FPDFBitmap_Gray,
            )
            try:
                width, height = int(bitmap.width), int(bitmap.height)
                pixels = _packed_rows(bytes(bitmap.buffer), width, height, int(bitmap.stride))
            finally:
                bitmap.close()
        finally:
            page.close()
        return PageImage(page_no=page_no, width=width, height=height, dpi=dpi, pixels=pixels)

    def _load_page(self, page_no: int) -> Any:
        if not 1 <= page_no <= self.page_count:
            raise ValueError(f"page {page_no} out of range 1..{self.page_count}")
        return self._pdf[page_no - 1]

    def _read_page(self, index: int) -> PageResult:
        page_no = index + 1
        try:
            page = self._pdf[index]
        except pdfium.PdfiumError:
            # One broken page must not sink a 1000-page document; OCR gets a try at it.
            return PageResult(
                page_no=page_no,
                text="",
                method=PageMethod.TEXT_LAYER,
                needs_ocr=True,
                preprocess={"ocr_reason": OcrReason.PAGE_UNREADABLE},
            )
        try:
            textpage = page.get_textpage()
            try:
                raw_text: str = textpage.get_text_range()
            finally:
                textpage.close()
            coverage = _image_coverage(page)
        finally:
            page.close()

        text = clean_text(raw_text)
        reason = ocr_reason(text, coverage)
        return PageResult(
            page_no=page_no,
            text=text,
            method=PageMethod.TEXT_LAYER,
            needs_ocr=reason is not None,
            preprocess={"ocr_reason": reason} if reason else {},
        )


def _image_coverage(page: Any) -> float:
    """Share of the page area covered by images (0..1, overlaps can only overcount)."""
    width, height = (float(v) for v in page.get_size())
    page_area = width * height
    if page_area <= 0:
        return 0.0
    covered = 0.0
    for image in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE]):
        left, bottom, right, top = (float(v) for v in image.get_bounds())
        clipped_w = max(0.0, min(right, width) - max(left, 0.0))
        clipped_h = max(0.0, min(top, height) - max(bottom, 0.0))
        covered += clipped_w * clipped_h
    return min(1.0, covered / page_area)


def _capped_dpi(width_pt: float, height_pt: float, dpi: float) -> float:
    pixels = (width_pt * dpi / POINTS_PER_INCH) * (height_pt * dpi / POINTS_PER_INCH)
    if pixels <= MAX_RENDER_PIXELS:
        return dpi
    return dpi * math.sqrt(MAX_RENDER_PIXELS / pixels)


def _packed_rows(buffer: bytes, width: int, height: int, stride: int) -> bytes:
    """Drop the padding PDFium may add at the end of each row."""
    if stride == width:
        return buffer[: width * height]
    return b"".join(buffer[row * stride : row * stride + width] for row in range(height))
