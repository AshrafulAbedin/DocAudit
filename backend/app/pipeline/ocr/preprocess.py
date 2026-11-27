"""Image clean-up before OCR. Small pure functions: 8-bit grayscale numpy array in, same out.

Default chain (`prepare`), chosen by measuring Tesseract on synthetic scans (clean, skewed,
noisy, unevenly lit, low resolution):

    upscale -> normalize_background -> denoise -> fix_orientation -> deskew

Findings that shaped it:
  * Noise without a median filter made Tesseract read nothing and take 20+ s per page.
  * Uneven lighting broke skew estimation until the background was flattened first.
  * Denoising a low-resolution image before upscaling destroyed thin strokes.
  * A final adaptive threshold made results *worse* (0/18 words on noisy pages); Tesseract
    binarises internally and does better on the cleaned grayscale. `binarize` (Otsu) is
    kept for experiments but is not in the default chain.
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
MIN_INK_RATIO = 0.002  # below this the page is blank: nothing to deskew

# Returns how many degrees (0/90/180/270, clockwise) to rotate the image to make it upright.
RotationDetector = Callable[[Gray], int]


@dataclass(slots=True)
class Prepared:
    image: Gray
    info: dict[str, Any] = field(default_factory=dict)  # numbers only: goes to pages.preprocess


def prepare(
    image: Gray, *, dpi: float | None, detect_rotation: RotationDetector | None = None
) -> Prepared:
    info: dict[str, Any] = {}
    factor = upscale_factor(image.shape[1], image.shape[0], dpi)
    if factor > 1:
        image = upscale(image, factor)
        info["upscale"] = round(factor, 2)
    image = normalize_background(image)
    image = denoise(image)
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


def normalize_background(image: Gray) -> Gray:
    """Divide by the estimated background (morphological closing removes the text), so
    shadows and uneven lighting become a flat white page."""
    kernel_size = max(15, (min(image.shape) // 30) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (kernel_size, kernel_size))
    background = cv2.morphologyEx(image, cv2.MORPH_CLOSE, kernel)
    return cv2.divide(image, background, scale=255).astype(np.uint8)


def denoise(image: Gray) -> Gray:
    """3x3 median: removes salt-and-pepper / sensor noise, keeps edges (fast, unlike NLM)."""
    return cv2.medianBlur(image, 3).astype(np.uint8)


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
