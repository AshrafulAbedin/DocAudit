"""Tesseract OCR behind a small interface (`OcrEngine`), so tests can use a fake engine and
the pipeline never touches pytesseract directly.

Errors:
  * `OcrUnavailableError`: the engine itself is missing/broken. Every page would fail, so
    the caller stops instead of trying 1000 pages.
  * `OcrPageError`: this one page failed (timeout, Tesseract error). The caller records it
    and carries on with the other pages.

Settings measured on synthetic scans: `--oem 1 --psm 3` (LSTM + automatic layout) with
`preserve_interword_spaces=1` is the primary pass; when a page comes back with low
confidence (common on dense Bengali forms, tables, or faint photos), `--psm 6` and an
Otsu-binarized `--psm 3` fallback are tried and the higher-quality result is kept.
"""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

import numpy as np
import pytesseract

from app.pipeline.ingest.text import usable_char_count
from app.pipeline.ocr.preprocess import Gray, add_border, binarize, needs_border

logger = logging.getLogger(__name__)

# Below this the orientation guess is not trusted (clear pages score ~2.5-3).
MIN_ORIENTATION_CONFIDENCE = 2.0
TWO_PLACES = Decimal("0.01")
# Trigger fallback passes when the primary --psm 3 pass looks weak on a non-blank page.
RETRY_CONFIDENCE_THRESHOLD = Decimal("72.00")
MIN_FALLBACK_CONFIDENCE = Decimal("55.00")
RETRY_MIN_WORDS = 8
MIN_NON_BLANK_STD = 2.0
FALLBACK_IMPROVEMENT_FACTOR = 1.10

_BASE_CONFIG = "--oem 1 -c preserve_interword_spaces=1"


class OcrUnavailableError(Exception):
    pass


class OcrPageError(Exception):
    """One page failed. The message is a short category (no document text)."""


@dataclass(frozen=True, slots=True)
class OcrOutput:
    text: str
    confidence: Decimal | None  # mean word confidence 0-100; None when no words were found
    word_count: int
    meta: dict[str, Any] = field(default_factory=dict, compare=False)


class OcrEngine(Protocol):
    def recognize(self, image: Gray) -> OcrOutput: ...

    def detect_rotation(self, image: Gray) -> int: ...


def _needs_retry(output: OcrOutput, image: Gray) -> bool:
    if float(np.std(image)) < MIN_NON_BLANK_STD:
        return False
    return (
        output.confidence is None
        or output.confidence < RETRY_CONFIDENCE_THRESHOLD
        or output.word_count < RETRY_MIN_WORDS
    )


def _quality_score(output: OcrOutput) -> float:
    """Rank competing OCR passes: real letters/digits (incl. Bengali) weighted quadratically
    by confidence so low-confidence garbage tokens cannot outscore real words."""
    usable = usable_char_count(output.text)
    if usable == 0 or output.confidence is None:
        return 0.0
    conf_ratio = float(output.confidence) / 100.0
    return usable * (conf_ratio**2)


def _is_better_fallback(attempt: OcrOutput, best: OcrOutput) -> bool:
    """Accept a retry pass only when it is genuinely confident and materially better."""
    if attempt.confidence is None or attempt.confidence < MIN_FALLBACK_CONFIDENCE:
        return False
    attempt_score = _quality_score(attempt)
    if attempt_score <= 0:
        return False
    best_score = _quality_score(best)
    if best_score == 0:
        return True
    best_conf = best.confidence if best.confidence is not None else Decimal(0)
    if attempt.confidence < best_conf - Decimal("5.00"):
        return False
    return attempt_score > best_score * FALLBACK_IMPROVEMENT_FACTOR


class TesseractEngine:
    """`languages`: Tesseract codes joined by "+" ("eng+ben"). Those not installed are left
    out with a warning (a dev machine may only have English); if none is installed, every
    page would fail, so that is `OcrUnavailableError`."""

    def __init__(
        self,
        cmd: str,
        languages: str,
        timeout_s: float,
        *,
        retry_on_low_confidence: bool = True,
    ) -> None:
        self.cmd = cmd
        self.languages = languages
        self.timeout_s = timeout_s
        self.retry_on_low_confidence = retry_on_low_confidence
        self._usable: str | None = None  # `languages` minus missing ones, found on first use

    def usable_languages(self) -> str:
        if self._usable is None:
            wanted = [code for code in self.languages.split("+") if code.strip()]
            try:
                installed = set(self._call(pytesseract.get_languages, config=""))
            except OcrPageError:
                installed = set(wanted)  # can't list them: let Tesseract decide per page
            usable = [code for code in wanted if code in installed]
            if not usable:
                raise OcrUnavailableError("tesseract language data missing")
            missing = [code for code in wanted if code not in installed]
            if missing:
                logger.warning(
                    "tesseract language data not installed, left out",
                    extra={"missing": missing, "using": usable},
                )
            self._usable = "+".join(usable)
        return self._usable

    def version(self) -> str:
        """Fails fast with `OcrUnavailableError` if the binary can't run."""
        return str(self._call(pytesseract.get_tesseract_version))

    def _run_pass(self, image: Gray, psm: int) -> OcrOutput:
        data = self._call(
            pytesseract.image_to_data,
            image,
            lang=self.usable_languages(),
            config=f"{_BASE_CONFIG} --psm {psm}",
            output_type=pytesseract.Output.DICT,
            timeout=self.timeout_s,
        )
        return output_from_data(data)

    def recognize(self, image: Gray) -> OcrOutput:
        working = (
            add_border(image, value=int(np.percentile(image, 90))) if needs_border(image) else image
        )
        best = self._run_pass(working, psm=3)
        selected_mode = "psm3"

        if self.retry_on_low_confidence and _needs_retry(best, image):
            candidates: list[tuple[str, Gray, int]] = [
                ("psm6", working, 6),
                ("otsu_psm3", binarize(working), 3),
            ]
            for label, candidate_img, psm in candidates:
                try:
                    attempt = self._run_pass(candidate_img, psm=psm)
                except OcrPageError:
                    continue
                if _is_better_fallback(attempt, best):
                    best = attempt
                    selected_mode = label
                    if (
                        best.confidence is not None
                        and best.confidence >= RETRY_CONFIDENCE_THRESHOLD
                        and best.word_count >= RETRY_MIN_WORDS
                    ):
                        break

        return OcrOutput(
            text=best.text,
            confidence=best.confidence,
            word_count=best.word_count,
            meta={"ocr_engine": "tesseract", "ocr_pass": selected_mode},
        )

    def detect_rotation(self, image: Gray) -> int:
        """Clockwise degrees (0/90/180/270) that make the page upright; 0 when unsure."""
        try:
            osd = self._call(
                pytesseract.image_to_osd,
                image,
                config="--psm 0",  # orientation and script detection only
                output_type=pytesseract.Output.DICT,
                timeout=self.timeout_s,
            )
        except OcrPageError:
            return 0  # e.g. "too few characters": nothing to orient, OCR proceeds as is
        if float(osd.get("orientation_conf", 0)) < MIN_ORIENTATION_CONFIDENCE:
            return 0
        return int(osd.get("rotate", 0)) % 360

    def _call(self, func: Any, *args: Any, **kwargs: Any) -> Any:
        pytesseract.pytesseract.tesseract_cmd = self.cmd
        try:
            return func(*args, **kwargs)
        except pytesseract.TesseractNotFoundError:
            raise OcrUnavailableError("tesseract binary not found") from None
        except pytesseract.TesseractError as exc:
            if "Failed loading language" in str(exc.message):
                raise OcrUnavailableError("tesseract language data missing") from None
            raise OcrPageError("tesseract error") from None
        except RuntimeError as exc:  # pytesseract signals its timeout this way
            if "timeout" in str(exc).lower():
                raise OcrPageError("timeout") from None
            raise


def output_from_data(data: Mapping[str, Sequence[Any]]) -> OcrOutput:
    """Rebuild text from `image_to_data` (one call gives words *and* confidences).

    Words on a Tesseract line are joined by spaces, lines by newlines, and paragraphs or
    blocks are separated by a blank line. Every recognised word is kept, low confidence
    included: the confidence is reported, nothing is dropped or guessed.
    """
    lines: list[str] = []
    confidences: list[float] = []
    current: tuple[int, int, int] | None = None
    paragraph: tuple[int, int] | None = None
    words: list[str] = []

    for i, raw_word in enumerate(data["text"]):
        word = str(raw_word).strip()
        conf = float(data["conf"][i])
        if not word or conf < 0:
            continue
        key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
        if key != current:
            if words:
                lines.append(" ".join(words))
                words = []
            if paragraph is not None and key[:2] != paragraph:
                lines.append("")
            current, paragraph = key, key[:2]
        words.append(word)
        confidences.append(conf)
    if words:
        lines.append(" ".join(words))

    confidence = None
    if confidences:
        mean = min(100.0, max(0.0, sum(confidences) / len(confidences)))
        confidence = Decimal(str(mean)).quantize(TWO_PLACES)
    return OcrOutput(text="\n".join(lines), confidence=confidence, word_count=len(confidences))
