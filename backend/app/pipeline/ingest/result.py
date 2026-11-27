"""What the ingesters produce: one `PageResult` per page/frame/sheet, and `PageImage` for
anything that has to go through OCR."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.db.enums import PageMethod


@dataclass(frozen=True, slots=True)
class PageResult:
    page_no: int  # 1-based
    text: str  # cleaned, may be "" (never invented: only what the source contains)
    method: PageMethod
    confidence: Decimal | None = None  # OCR mean word confidence 0-100; None for text layers
    needs_ocr: bool = False  # the text layer is missing or unusable; OCR should replace it
    sheet_name: str | None = None
    # How the page was processed (OCR reason, dpi, deskew angle...). IDs/numbers only.
    preprocess: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PageImage:
    """A page as pixels: 8-bit grayscale, row-major, exactly `width * height` bytes.

    Library-neutral on purpose: `numpy.frombuffer(...).reshape(height, width)` for OpenCV,
    `PIL.Image.frombytes("L", (width, height), pixels)` for Pillow.
    """

    page_no: int
    width: int
    height: int
    dpi: float | None  # None when the source doesn't say (many photos)
    pixels: bytes
