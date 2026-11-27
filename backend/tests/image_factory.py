"""Synthetic "scans" for OCR tests: rendered invoice text with optional skew, noise,
blur and uneven lighting. Uses Pillow's bundled font, so results match on every OS."""

import io
from collections.abc import Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

INVOICE_LINES = (
    "ACME Supplies Ltd",
    "Invoice No: INV-2026-0042",
    "Invoice Date: 2026-11-01",
    "Subtotal: 1,000.00",
    "VAT 15%: 150.00",
    "Total Due: 1,150.00 USD",
)


def text_page(
    lines: Sequence[str] = INVOICE_LINES,
    *,
    dpi: int = 300,
    size_in: tuple[float, float] = (8.5, 4.0),
    angle: float = 0.0,
    noise: float = 0.0,
    blur: float = 0.0,
    shade: bool = False,
) -> Image.Image:
    """Grayscale page with 12 pt text. `angle` rotates counter-clockwise (a skewed scan)."""
    width, height = int(size_in[0] * dpi), int(size_in[1] * dpi)
    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=int(12 / 72 * dpi))
    for i, line in enumerate(lines):
        draw.text((int(dpi * 0.8), int(dpi * 0.5) + i * int(dpi * 0.25)), line, fill=20, font=font)
    if angle:
        image = image.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)
    if blur:
        image = image.filter(ImageFilter.GaussianBlur(blur))
    pixels = np.asarray(image).astype(np.int16)
    if shade:  # a shadow growing towards the right edge
        pixels = pixels - np.linspace(0, 90, pixels.shape[1])[None, :].astype(np.int16)
    if noise:
        rng = np.random.default_rng(1)
        pixels = pixels + rng.normal(0, noise, pixels.shape).astype(np.int16)
    result = Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8), mode="L")
    result.info["dpi"] = (dpi, dpi)
    return result


def encode(image: Image.Image, fmt: str, **params: object) -> bytes:
    out = io.BytesIO()
    if "dpi" not in params and "dpi" in image.info:
        params["dpi"] = image.info["dpi"]
    image.save(out, format=fmt, **params)
    return out.getvalue()


def multi_frame_tiff(frames: Sequence[Image.Image], dpi: int = 300) -> bytes:
    out = io.BytesIO()
    frames[0].save(
        out,
        format="TIFF",
        save_all=True,
        append_images=list(frames[1:]),
        compression="tiff_deflate",
        dpi=(dpi, dpi),
    )
    return out.getvalue()


def words_found(text: str, lines: Sequence[str] = INVOICE_LINES) -> float:
    """Share of the expected words that appear in `text` (OCR quality score, 0..1)."""
    expected = " ".join(lines).split()
    got = set(text.split())
    return sum(word in got for word in expected) / len(expected)
