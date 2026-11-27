"""Image ingestion (JPG / PNG / TIFF, including multi-frame TIFF) with Pillow.

Every frame becomes one page, delivered as an 8-bit grayscale `PageImage` for OCR.

Decompression-bomb guard: the pixel count is checked from the header *before* any pixel
data is decoded, so a 50 KB file claiming 100,000 x 100,000 pixels is rejected without
allocating 10 GB. Pillow's own limit is set to the same value as a second line of defence.

Usage:
    with ImageFile(path) as source:
        for page_no in range(1, source.frame_count + 1):
            image = source.frame(page_no)
"""

import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import TracebackType
from typing import Self

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from app.pipeline.ingest.errors import CorruptedFileError, ImageTooLargeError
from app.pipeline.ingest.result import PageImage
from app.pipeline.ocr.limits import MAX_OCR_PIXELS

MAX_IMAGE_PIXELS = MAX_OCR_PIXELS  # per frame
MAX_FRAMES = 2000  # a TIFF can hold thousands of tiny frames: bound the work per file

# Pillow warns above this and raises above twice this; `_bomb_guard` turns the warning into
# an error too. Process-wide, but this module is the only place images are opened.
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

WHITE = (255, 255, 255, 255)


class ImageFile:
    def __init__(self, path: Path) -> None:
        try:
            with _bomb_guard():
                self._image = Image.open(path)  # lazy: reads the header only
        except (Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise ImageTooLargeError from None
        except (UnidentifiedImageError, OSError, ValueError):
            raise CorruptedFileError("The image is damaged and could not be read") from None
        try:
            self._check_size()
            self.frame_count: int = int(getattr(self._image, "n_frames", 1))
        except (OSError, ValueError, EOFError):
            self.close()
            raise CorruptedFileError("The image is damaged and could not be read") from None
        except ImageTooLargeError:
            self.close()
            raise
        if self.frame_count > MAX_FRAMES:
            self.close()
            raise ImageTooLargeError(f"The image has more than {MAX_FRAMES} frames")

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
        self._image.close()

    def frame(self, page_no: int) -> PageImage:
        """Decode one frame (1-based). Raises `CorruptedFileError` if it can't be decoded."""
        if not 1 <= page_no <= self.frame_count:
            raise ValueError(f"frame {page_no} out of range 1..{self.frame_count}")
        try:
            with _bomb_guard():
                self._image.seek(page_no - 1)
                self._check_size()  # each TIFF frame has its own size
                frame = self._image.copy()  # decodes this frame only
        except (Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise ImageTooLargeError from None
        except (OSError, ValueError, EOFError, SyntaxError):
            raise CorruptedFileError(f"Frame {page_no} of the image is damaged") from None

        dpi = _dpi(frame)
        gray = to_grayscale(ImageOps.exif_transpose(frame))  # phone photos: honour rotation
        return PageImage(
            page_no=page_no,
            width=gray.width,
            height=gray.height,
            dpi=dpi,
            pixels=gray.tobytes(),
        )

    def _check_size(self) -> None:
        width, height = self._image.size
        if width * height > MAX_IMAGE_PIXELS:
            raise ImageTooLargeError(
                f"The image is too large to process ({width} x {height} pixels)"
            )
        if width == 0 or height == 0:
            raise ValueError("empty image")


@contextmanager
def _bomb_guard() -> Iterator[None]:
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        yield


def to_grayscale(image: Image.Image) -> Image.Image:
    """Any Pillow mode -> 8-bit "L", without turning content black or white by accident."""
    mode = image.mode
    if mode == "L":
        return image
    if mode.startswith("I;16") or mode in {"I", "F"}:
        # 16/32-bit and float scans: stretch the real range to 0-255 (a plain convert
        # clips everything above 255 to white).
        values = np.asarray(image, dtype=np.float64)
        low, high = float(values.min()), float(values.max())
        scaled = np.zeros_like(values) if high <= low else (values - low) * 255 / (high - low)
        return Image.fromarray(scaled.round().astype(np.uint8), mode="L")
    if "A" in mode or "transparency" in image.info:
        # Transparent pixels are often stored as black: lay the image on white paper first.
        rgba = image.convert("RGBA")
        paper = Image.new("RGBA", rgba.size, WHITE)
        return Image.alpha_composite(paper, rgba).convert("L")
    if mode in {"1", "P", "RGB"}:
        return image.convert("L")
    return image.convert("RGB").convert("L")  # CMYK, YCbCr, LAB...


def _dpi(image: Image.Image) -> float | None:
    dpi = image.info.get("dpi")
    try:
        value = float(dpi[0]) if dpi else 0.0
    except (TypeError, ValueError, IndexError):
        return None
    return value if value > 1 else None
