"""OCR preprocessing: pure image functions (no Tesseract needed)."""

import cv2
import numpy as np
import pytest

from app.pipeline.ocr import preprocess
from app.pipeline.ocr.limits import MAX_OCR_PIXELS
from tests.image_factory import text_page


def gray(**kwargs: object) -> preprocess.Gray:
    return np.asarray(text_page(**kwargs))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("shape", "dpi", "expected"),
    [
        pytest.param((3300, 2550), 300.0, 1.0, id="300 dpi page: as is"),
        pytest.param((2200, 1700), 200.0, 1.5, id="200 dpi: up to 300"),
        pytest.param((1100, 850), 100.0, 3.0, id="100 dpi: x3"),
        pytest.param((550, 425), 50.0, 4.0, id="50 dpi: capped at x4"),
        pytest.param((1100, 850), None, 3.0, id="no dpi: assume an 11 in page"),
        pytest.param((4000, 3000), 72.0, 1.0, id="phone photo claiming 72 dpi: ignored"),
        pytest.param((3000, 3000), 250.0, 1.0, id="250 dpi: good enough"),
    ],
)
def test_upscale_factor(shape: tuple[int, int], dpi: float | None, expected: float) -> None:
    height, width = shape
    assert preprocess.upscale_factor(width, height, dpi) == pytest.approx(expected, abs=0.01)


def test_upscale_never_exceeds_pixel_limit() -> None:
    width, height = 7000, 5000  # 35 MP at a claimed 100 dpi would want x3 = 315 MP

    factor = preprocess.upscale_factor(width, height, 100.0)

    assert (width * factor) * (height * factor) <= MAX_OCR_PIXELS * 1.001


@pytest.mark.parametrize("angle", [-6.0, -2.5, 0.0, 1.5, 4.0, 8.0])
def test_estimate_skew_recovers_rotation(angle: float) -> None:
    """The estimate is the correction: a page rotated by +a needs -a."""
    estimate = preprocess.estimate_skew(gray(angle=angle))

    assert estimate == pytest.approx(-angle, abs=0.3)


def test_skew_estimate_ignores_uneven_lighting() -> None:
    """Regression: a shadow used to read as a 10 degree skew."""
    image = preprocess.normalize_background(gray(shade=True, noise=15))

    assert abs(preprocess.estimate_skew(image)) < 0.5


def test_blank_page_has_no_skew() -> None:
    assert preprocess.estimate_skew(np.full((1000, 800), 255, np.uint8)) == 0.0


def test_normalize_background_flattens_a_shadow() -> None:
    image = gray(shade=True)
    left, right = image[:40, :200], image[:40, -200:]  # top margin: paper only
    assert right.mean() < left.mean() - 60  # before: right side clearly darker

    flat = preprocess.normalize_background(image)

    assert abs(float(flat[:40, -200:].mean()) - float(flat[:40, :200].mean())) < 10
    assert flat[:40].mean() > 240  # paper is white again


def test_denoise_removes_speckle_but_keeps_text() -> None:
    clean = gray()
    noisy = gray(noise=40)

    denoised = preprocess.denoise(noisy)

    error_before = np.abs(noisy.astype(int) - clean).mean()
    error_after = np.abs(denoised.astype(int) - clean).mean()
    assert error_after < error_before / 2


def test_binarize_gives_pure_black_and_white() -> None:
    assert set(np.unique(preprocess.binarize(gray(noise=10)))) <= {0, 255}


def test_rotate_fills_corners_with_white() -> None:
    rotated = preprocess.rotate(np.full((100, 200), 255, np.uint8), 10)

    assert rotated.shape == (100, 200)
    assert rotated.min() >= 250


@pytest.mark.parametrize(
    ("degrees", "shape"), [(0, (10, 20)), (90, (20, 10)), (180, (10, 20)), (270, (20, 10))]
)
def test_rotate_right_angle(degrees: int, shape: tuple[int, int]) -> None:
    assert preprocess.rotate_right_angle(np.zeros((10, 20), np.uint8), degrees).shape == shape


def test_rotate_right_angle_undoes_a_turned_page() -> None:
    image = gray()
    turned = cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE)

    assert np.array_equal(preprocess.rotate_right_angle(turned, 270), image)


@pytest.mark.parametrize(
    ("image", "expected_shape"),
    [
        (np.zeros((5, 6), np.uint8), (5, 6)),
        (np.zeros((5, 6, 1), np.uint8), (5, 6)),
        (np.zeros((5, 6, 3), np.uint8), (5, 6)),
        (np.zeros((5, 6, 4), np.uint8), (5, 6)),
    ],
)
def test_to_grayscale(image: np.ndarray, expected_shape: tuple[int, int]) -> None:  # type: ignore[type-arg]
    assert preprocess.to_grayscale(image).shape == expected_shape


def test_prepare_records_what_it_did() -> None:
    low_res_skewed = gray(dpi=150, angle=3)

    prepared = preprocess.prepare(low_res_skewed, dpi=150, detect_rotation=lambda _: 90)

    assert prepared.info["upscale"] == 2.0
    assert prepared.info["rotation"] == 90
    assert "deskew_angle" in prepared.info
    assert prepared.image.dtype == np.uint8


def test_prepare_leaves_a_clean_300_dpi_page_alone() -> None:
    prepared = preprocess.prepare(gray(), dpi=300, detect_rotation=lambda _: 0)

    assert prepared.info == {}


def test_estimate_noise_distinguishes_clean_from_noisy() -> None:
    assert preprocess.estimate_noise(gray()) < preprocess.NOISE_SIGMA_THRESHOLD
    assert preprocess.estimate_noise(gray(noise=15)) >= preprocess.NOISE_SIGMA_THRESHOLD
    assert preprocess.estimate_noise(gray(noise=40)) >= preprocess.NOISE_SIGMA_THRESHOLD


def on_white_page(scan: preprocess.Gray) -> preprocess.Gray:
    """A scan covering the top third of a larger, perfectly white PDF page."""
    page = np.full((scan.shape[0] * 3, scan.shape[1] + 200), 255, dtype=np.uint8)
    page[50 : 50 + scan.shape[0], 100 : 100 + scan.shape[1]] = scan
    return page


def test_estimate_noise_ignores_white_page_margins() -> None:
    # Regression: the white two thirds of the page pulled the median to 0, so a noisy scan
    # inside a PDF wasn't denoised and Tesseract read nothing (test_real_ocr_end_to_end).
    noisy = on_white_page(gray(noise=20))
    clean = on_white_page(gray())
    assert preprocess.estimate_noise(noisy) >= preprocess.NOISE_SIGMA_THRESHOLD
    assert preprocess.estimate_noise(clean) < preprocess.NOISE_SIGMA_THRESHOLD
    assert preprocess.prepare(noisy, dpi=300).info.get("denoised") is True
    assert "denoised" not in preprocess.prepare(clean, dpi=300).info


def test_estimate_noise_of_a_blank_page_is_zero() -> None:
    assert preprocess.estimate_noise(np.full((100, 100), 255, dtype=np.uint8)) == 0.0


def test_prepare_skips_median_blur_on_clean_pages_to_keep_thin_dots() -> None:
    """1px dots (Bengali nukta, anusvara, decimal points) survive on clean pages."""
    page = np.full((400, 400), 255, np.uint8)
    page[200, 200] = 0  # single dark pixel (medianBlur would erase it to 255)

    prepared = preprocess.prepare(page, dpi=300, detect_rotation=lambda _: 0)

    assert prepared.image[200, 200] == 0
    assert "denoised" not in prepared.info


def test_prepare_flattens_shadow_and_denoises_degraded_scans() -> None:
    prepared = preprocess.prepare(gray(shade=True, noise=25), dpi=300, detect_rotation=lambda _: 0)

    assert prepared.info.get("background_normalized") is True
    assert prepared.info.get("denoised") is True


def test_enhance_contrast_darkens_faint_ink_without_touching_clean_or_blank() -> None:
    clean = gray()
    assert preprocess.enhance_contrast(clean) is clean

    blank = np.full((200, 200), 240, np.uint8)
    assert preprocess.enhance_contrast(blank) is blank

    # Faint carbon-copy / thermal receipt: ink at 140 on paper at 235
    faint = np.full((300, 300), 235, np.uint8)
    faint[100:130, 50:250] = 140
    stretched = preprocess.enhance_contrast(faint)

    assert stretched is not faint
    assert int(stretched[115, 150]) < 40
    assert int(stretched[10, 10]) >= 250


def test_add_border_pads_with_white() -> None:
    img = np.zeros((20, 30), np.uint8)
    padded = preprocess.add_border(img, px=10)

    assert padded.shape == (40, 50)
    assert int(padded[0, 0]) == 255
    assert int(padded[10, 10]) == 0
