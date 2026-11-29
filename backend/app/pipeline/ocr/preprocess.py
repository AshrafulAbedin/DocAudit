"""Image clean-up before OCR. Small pure functions: 8-bit grayscale numpy array in, same out.

Default chain (`prepare`), adaptive so clean pages keep their thin strokes (critical for
Bengali diacritics/vowel signs and decimal points) while degraded scans and phone photos
get cleaned up:

    upscale -> [normalize_background] -> [enhance_contrast] -> [denoise]
            -> fix_orientation -> deskew

Findings that shaped it:
  * Noise without a median filter made Tesseract read nothing and take 20+ s per page.
  * Unconditional 3x3 median blur on clean pages eroded thin Bengali vowel signs and dots;
    estimating noise first (`estimate_noise`) runs median blur only when speckle is present.
  * Uneven lighting broke skew estimation until the background was flattened first; clean
    white pages skip morphological division so faint/colored headers are not washed out.
  * Denoising a low-resolution image before upscaling destroyed thin strokes.
  * A final adaptive threshold made results *worse* (0/18 words on noisy pages); Tesseract
    binarises internally and does better on the cleaned grayscale. `binarize` (Otsu) is
    kept for fallback retries and experiments, not the default chain.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np
import numpy.typing as npt

from app.pipeline.ocr.limits import MAX_OCR_PIXELS

Gray = npt.NDArray[np.uint8]

TARGET_DPI = 300
# A page longer than this (inches) means the dpi metadata is wrong (phones often say 72).
MAX_PLAUSIBLE_PAGE_INCHES = 17
ASSUMED_PAGE_INCHES = 11  # for images without usable dpi: assume a letter/A4 page
MAX_UPSCALE = 4.0
MAX_SKEW_DEGREES = 10.0
MIN_SKEW_DEGREES = 0.3  # smaller corrections blur more than they help
SKEW_ESTIMATE_WIDTH = 1000  # skew is estimated on a downscaled copy (fast)
BG_CHECK_WIDTH = 600  # illumination uniformity check on a downscaled copy (fast)
MIN_INK_RATIO = 0.002  # below this the page is blank: nothing to deskew
# Adaptive thresholds: clean digital/scanned pages stay untouched; noisy/shadowed pages trigger.
NOISE_SIGMA_THRESHOLD = 2.5
BG_SPREAD_THRESHOLD = 18.0
BG_MEDIAN_THRESHOLD = 235.0
FAINT_INK_PERCENTILE = 60.0
MIN_CONTRAST_SPAN = 30.0
DEFAULT_BORDER_PX = 16

_NOISE_KERNEL = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], dtype=np.float32)

# Returns how many degrees (0/90/180/270, clockwise) to rotate the image to make it upright.
RotationDetector = Callable[[Gray], int]


@dataclass(slots=True)
class Prepared:
    image: Gray
    info: dict[str, Any] = field(default_factory=dict)  # numbers/flags: goes to pages.preprocess


def prepare(
    image: Gray, *, dpi: float | None, detect_rotation: RotationDetector | None = None
) -> Prepared:
    info: dict[str, Any] = {}
    factor = upscale_factor(image.shape[1], image.shape[0], dpi)
    if factor > 1:
        image = upscale(image, factor)
        info["upscale"] = round(factor, 2)
    if needs_background_normalization(image):
        image = normalize_background(image)
        info["background_normalized"] = True
    if estimate_noise(image) >= NOISE_SIGMA_THRESHOLD:
        image = denoise(image)
        info["denoised"] = True
    stretched = enhance_contrast(image)
    if stretched is not image:
        image = stretched
        info["contrast_stretched"] = True
    if detect_rotation is not None:
        rotation = detect_rotation(image)
        if rotation:
            image = rotate_right_angle(image, rotation)
            info["rotation"] = rotation
    angle = estimate_skew(image)
    if abs(angle) >= MIN_SKEW_DEGREES:
        image = rotate(image, angle)
        info["deskew_angle"] = round(angle, 2)
    return Prepared(image=image, info=info)


def to_grayscale(image: npt.NDArray[np.uint8]) -> Gray:
    if image.ndim == 2:
        return image
    channels = image.shape[2]
    if channels == 1:
        return image[:, :, 0]
    code = cv2.COLOR_BGRA2GRAY if channels == 4 else cv2.COLOR_BGR2GRAY
    return cv2.cvtColor(image, code).astype(np.uint8)


def effective_dpi(width: int, height: int, dpi: float | None) -> float:
    long_side = max(width, height)
    if dpi and dpi > 0 and long_side / dpi <= MAX_PLAUSIBLE_PAGE_INCHES:
        return dpi
    return long_side / ASSUMED_PAGE_INCHES


def upscale_factor(width: int, height: int, dpi: float | None) -> float:
    """How much to enlarge so text reaches ~300 dpi (Tesseract's sweet spot)."""
    source_dpi = effective_dpi(width, height, dpi)
    if source_dpi >= TARGET_DPI * 0.83:  # ~250 dpi is already fine
        return 1.0
    factor = min(MAX_UPSCALE, TARGET_DPI / source_dpi)
    pixel_cap = math.sqrt(MAX_OCR_PIXELS / max(1, width * height))
    return max(1.0, min(factor, pixel_cap))


def upscale(image: Gray, factor: float) -> Gray:
    return cv2.resize(image, None, fx=factor, fy=factor, interpolation=cv2.INTER_CUBIC).astype(
        np.uint8
    )


def needs_background_normalization(image: Gray) -> bool:
    """True when the paper background is noticeably dark or unevenly lit (shadows, photos)."""
    if image.size == 0:
        return False
    small = image
    if image.shape[1] > BG_CHECK_WIDTH:
        scale = BG_CHECK_WIDTH / image.shape[1]
        small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA).astype(
            np.uint8
        )
    kernel_size = max(15, (min(small.shape) // 25) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (kernel_size, kernel_size))
    bg = cv2.morphologyEx(small, cv2.MORPH_CLOSE, kernel)
    p5, p50, p95 = (float(v) for v in np.percentile(bg, [5, 50, 95]))
    return (p95 - p5) > BG_SPREAD_THRESHOLD or p50 < BG_MEDIAN_THRESHOLD


def normalize_background(image: Gray) -> Gray:
    """Divide by the estimated background (morphological closing removes the text), so
    shadows and uneven lighting become a flat white page."""
    kernel_size = max(15, (min(image.shape) // 30) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (kernel_size, kernel_size))
    background = cv2.morphologyEx(image, cv2.MORPH_CLOSE, kernel)
    return cv2.divide(image, background, scale=255).astype(np.uint8)


def enhance_contrast(image: Gray) -> Gray:
    """Stretch washed-out ink (faint thermal/carbon copies, dim phone photos) toward black
    without altering already-crisp pages or amplifying blank-page noise."""
    if image.size == 0:
        return image
    p_low, p_high = (float(v) for v in np.percentile(image, [0.5, 99.0]))
    if p_low <= FAINT_INK_PERCENTILE or (p_high - p_low) < MIN_CONTRAST_SPAN:
        return image
    black_point = p_low * 0.90
    scale = 255.0 / max(1.0, p_high - black_point)
    stretched = np.clip((image.astype(np.float32) - black_point) * scale, 0.0, 255.0)
    return np.asarray(stretched, dtype=np.uint8)


def estimate_noise(image: Gray) -> float:
    """Fast noise std-dev estimate (Immerkaer 1996, median-based so crisp text edges don't
    inflate it). Clean pages score ~0; noisy scans/photos score well above 3.

    Measured inside the content box only: a scan or photo that covers part of a PDF page
    sits in pure-white margins, and those margins would pull the median to 0 however noisy
    the scan is (a noisy scan was then not denoised, and Tesseract read nothing)."""
    image = _content_box(image)
    if image.shape[0] < 3 or image.shape[1] < 3:
        return 0.0
    response = np.abs(cv2.filter2D(image.astype(np.float32), -1, _NOISE_KERNEL))
    return float(np.median(response)) / (6.0 * 0.67448975)


def _content_box(image: Gray) -> Gray:
    """The image without its exactly-white outer margins (all of it if nothing is left)."""
    marked = image < 255
    rows = np.flatnonzero(marked.any(axis=1))
    cols = np.flatnonzero(marked.any(axis=0))
    if rows.size == 0 or cols.size == 0:
        return image
    return image[rows[0] : rows[-1] + 1, cols[0] : cols[-1] + 1]


def denoise(image: Gray) -> Gray:
    """3x3 median: removes salt-and-pepper / sensor noise, keeps edges (fast, unlike NLM)."""
    return cv2.medianBlur(image, 3).astype(np.uint8)


def needs_border(image: Gray, *, margin_px: int = 4, dark_threshold: int = 110) -> bool:
    """True only when dark ink touches an outer edge (tightly cropped receipts/screenshots).
    Padding full pages with pure white creates a synthetic frame on noisy paper that hurts
    Tesseract's page segmentation."""
    if image.shape[0] <= margin_px * 2 or image.shape[1] <= margin_px * 2:
        return False
    edges = (
        image[:margin_px, :],
        image[-margin_px:, :],
        image[:, :margin_px],
        image[:, -margin_px:],
    )
    return any(float(np.percentile(edge, 5)) < dark_threshold for edge in edges)


def add_border(image: Gray, px: int = DEFAULT_BORDER_PX, *, value: int = 255) -> Gray:
    """Pad a tightly cropped page so Tesseract doesn't drop characters touching an edge."""
    if px <= 0:
        return image
    return cv2.copyMakeBorder(image, px, px, px, px, cv2.BORDER_CONSTANT, value=(value,)).astype(
        np.uint8
    )


def binarize(image: Gray) -> Gray:
    """Otsu black/white. Not in the default chain (see module docstring)."""
    _, black_white = cv2.threshold(image, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return black_white.astype(np.uint8)


def estimate_skew(image: Gray) -> float:
    """Degrees to rotate (counter-clockwise positive) so text lines are horizontal.

    Projection profile: when lines are level, the row sums of ink are spiky (rows of text,
    rows of gap), so their variance peaks. Coarse search in 0.5 deg steps, then 0.1.
    """
    small: Gray = image
    if image.shape[1] > SKEW_ESTIMATE_WIDTH:
        scale = SKEW_ESTIMATE_WIDTH / image.shape[1]
        small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA).astype(
            np.uint8
        )
    # Adaptive threshold, so a shadow on one side doesn't look like a block of ink.
    ink = 255 - cv2.adaptiveThreshold(
        small, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 51, 15
    )
    if np.count_nonzero(ink) < MIN_INK_RATIO * ink.size:
        return 0.0

    height, width = ink.shape
    center = (width / 2, height / 2)

    def sharpness(angle: float) -> float:
        matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
        rotated = cv2.warpAffine(ink, matrix, (width, height), flags=cv2.INTER_NEAREST)
        return float(np.var(rotated.sum(axis=1, dtype=np.float64)))

    coarse = max(np.arange(-MAX_SKEW_DEGREES, MAX_SKEW_DEGREES + 0.01, 0.5), key=sharpness)
    fine = max(np.arange(coarse - 0.5, coarse + 0.51, 0.1), key=sharpness)
    return float(np.clip(fine, -MAX_SKEW_DEGREES, MAX_SKEW_DEGREES))


def rotate(image: Gray, angle: float) -> Gray:
    """Rotate by `angle` degrees (counter-clockwise), filling uncovered corners with white."""
    height, width = image.shape
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
    return cv2.warpAffine(
        image, matrix, (width, height), flags=cv2.INTER_CUBIC, borderValue=(255,)
    ).astype(np.uint8)


_RIGHT_ANGLES = {
    90: cv2.ROTATE_90_CLOCKWISE,
    180: cv2.ROTATE_180,
    270: cv2.ROTATE_90_COUNTERCLOCKWISE,
}


def rotate_right_angle(image: Gray, degrees_clockwise: int) -> Gray:
    code = _RIGHT_ANGLES.get(degrees_clockwise % 360)
    return image if code is None else cv2.rotate(image, code).astype(np.uint8)
