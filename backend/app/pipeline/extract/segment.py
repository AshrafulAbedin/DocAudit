"""Invoice segmentation: where does each invoice start in a multi-invoice PDF?

Cheap heuristics first (PLAN.md §"Segment before calling the LLM"), per page:

    "Page 1 of N"                     → starts an invoice           (certain)
    "Page 2 of N" (or later)          → continues one               (certain)
    an invoice number seen before     → continues                   (certain)
    a different invoice number        → starts                      (certain)
    blank page / no header at all     → continues                   (certain enough)
    first number of a segment that had none, or an "Invoice" title with no number
                                      → unsure: asked to the LLM (one cheap call per page,
                                        low effort, capped), or a default when there is none

A segment with any guessed boundary is marked `uncertain`; the pipeline turns that into a
review warning. Spreadsheets are not segmented here (one row group per invoice, see
`extract/columns.py`).
"""

import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from app.pipeline.extract.invoice import SourcePage, defuse_tags
from app.pipeline.extract.llm_client import LLMClient, LLMError, LLMRequest, LLMUsage
from app.pipeline.extract.normalize import normalize_invoice_number
from app.pipeline.extract.prompts import Prompt, load_prompt

logger = logging.getLogger(__name__)

CLASSIFY_PROMPT: Final[Prompt] = load_prompt("classify_page", 1)
MAX_CLASSIFIED_PAGES: Final = 40  # LLM calls per document; beyond that, defaults (+ uncertain)
CLASSIFY_CONTEXT_CHARS: Final = 1500  # of each page shown to the classifier
SURE_CONFIDENCE: Final = 0.7
HEADER_LINES: Final = 15
FOOTER_LINES: Final = 15

_PAGE_OF = re.compile(r"\bpage\s+(\d{1,4})\s*(?:of|/)\s*(\d{1,4})\b", re.IGNORECASE)
_INVOICE_NUMBER = re.compile(
    # [ \t], not \s: a label and its number sit on one line ("INVOICE" above "Invoice No: 1")
    r"\b(?:tax[ \t]+invoice|invoice|inv|bill|credit[ \t]+note|debit[ \t]+note)[ \t]*"
    r"(?:no|number|num|nr|#)?[ \t]*\.?[ \t]*[:#]?[ \t]*"
    r"(?P<number>[A-Za-z0-9][A-Za-z0-9\-/_.]{1,30})",
    re.IGNORECASE,
)
_DATE_LIKE = re.compile(r"^\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}$")
_TITLE = re.compile(
    r"^\W*(?:tax\s+invoice|commercial\s+invoice|invoice|credit\s+note|debit\s+note|bill)\b",
    re.IGNORECASE,
)
_TOTAL = re.compile(
    r"\b(?:grand\s+total|total\s+due|amount\s+due|balance\s+due|invoice\s+total|total)\b",
    re.IGNORECASE,
)

CLASSIFY_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "starts_new_invoice": {"type": "boolean"},
        "confidence": {"type": "number", "description": "0 to 1"},
    },
    "required": ["starts_new_invoice", "confidence"],
    "additionalProperties": False,
}


class Boundary(StrEnum):
    START = "start"
    CONTINUE = "continue"
    UNSURE = "unsure"


@dataclass(frozen=True, slots=True)
class PageSignals:
    page_no: int
    blank: bool
    page_of: tuple[int, int] | None
    invoice_numbers: frozenset[str]  # normalized keys (normalize_invoice_number)
    has_title: bool
    has_total: bool


def find_invoice_numbers(text: str) -> frozenset[str]:
    """Labelled invoice numbers ("Invoice No: INV-2024-0042", "Invoice #123"), as keys."""
    found: set[str] = set()
    for match in _INVOICE_NUMBER.finditer(text):
        candidate = match["number"].rstrip(".-/_")
        if not any(ch.isdigit() for ch in candidate) or _DATE_LIKE.match(candidate):
            continue  # "Invoice Date", "Invoice 14/03/2024"
        if key := normalize_invoice_number(candidate):
            found.add(key)
    return frozenset(found)


def page_signals(page: SourcePage) -> PageSignals:
    lines = [line for line in page.text.splitlines() if line.strip()]
    page_of = None
    if match := _PAGE_OF.search(page.text):
        number, count = int(match[1]), int(match[2])
        if 1 <= number <= count:
            page_of = (number, count)
    return PageSignals(
        page_no=page.page_no,
        blank=not lines,
        page_of=page_of,
        invoice_numbers=find_invoice_numbers(page.text),
        has_title=any(_TITLE.match(line) for line in lines[:HEADER_LINES]),
        has_total=any(_TOTAL.search(line) for line in lines[-FOOTER_LINES:]),
    )


def decide(
    previous: PageSignals, segment_numbers: frozenset[str], page: PageSignals
) -> tuple[Boundary, str]:
    """Is `page` the start of a new invoice? Returns the decision and a reason code."""
    if page.blank:
        return Boundary.CONTINUE, "blank_page"
    if page.page_of is not None:
        if page.page_of[0] == 1:
            return Boundary.START, "page_1_of_n"
        return Boundary.CONTINUE, "page_k_of_n"
    if page.invoice_numbers:
        if page.invoice_numbers & segment_numbers:
            return Boundary.CONTINUE, "same_invoice_number"
        if segment_numbers:
            return Boundary.START, "new_invoice_number"
        return Boundary.UNSURE, "first_invoice_number"
    if page.has_title:
        return Boundary.UNSURE, "title_without_number"
    return Boundary.CONTINUE, "no_new_header"


def default_for_unsure(previous: PageSignals, page: PageSignals) -> bool:
    """Without a classifier: a new title right after a page that ended with a total starts
    a new invoice; anything else continues (a split invoice is easier to spot than two
    invoices merged... and the segment is flagged either way)."""
    return page.has_title and previous.has_total


# --- LLM classifier for unsure pages -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Classification:
    starts_new_invoice: bool
    sure: bool


class LLMPageClassifier:
    """Asks the LLM about one page boundary (low effort, small reply). Errors are not
    fatal: the caller falls back to the default and flags the segment."""

    def __init__(self, llm: LLMClient) -> None:
        self.llm = llm
        self.calls = 0
        self.usage = LLMUsage()

    def __call__(self, previous: SourcePage, page: SourcePage) -> Classification | None:
        user = (
            "Does the second page start a new invoice?\n\n"
            f"<previous_page>\n{defuse_tags(previous.text[-CLASSIFY_CONTEXT_CHARS:])}\n"
            "</previous_page>\n"
            f"<page>\n{defuse_tags(page.text[:CLASSIFY_CONTEXT_CHARS])}\n</page>"
        )
        request = LLMRequest(
            system=CLASSIFY_PROMPT.text,
            user=user,
            schema=CLASSIFY_SCHEMA,
            purpose=CLASSIFY_PROMPT.id,
            max_output_tokens=4000,
            effort="low",
        )
        self.calls += 1
        try:
            result = self.llm.complete_json(request)
        except LLMError as exc:
            self.usage += exc.usage
            logger.warning("page classification failed", extra={"reason": exc.reason})
            return None
        self.usage += result.usage
        starts = result.data.get("starts_new_invoice")
        confidence = result.data.get("confidence")
        if not isinstance(starts, bool) or not isinstance(confidence, int | float):
            return None
        return Classification(starts, confidence >= SURE_CONFIDENCE)


PageClassifier = Callable[[SourcePage, SourcePage], Classification | None]


# --- segmentation --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Segment:
    pages: tuple[SourcePage, ...]
    uncertain: bool  # a boundary of this segment was guessed
    reasons: tuple[str, ...]  # how each page joined (first page: why it started)

    @property
    def page_start(self) -> int:
        return self.pages[0].page_no

    @property
    def page_end(self) -> int:
        return self.pages[-1].page_no


@dataclass(slots=True)
class _Open:
    pages: list[SourcePage] = field(default_factory=list)
    numbers: frozenset[str] = frozenset()
    uncertain: bool = False
    reasons: list[str] = field(default_factory=list)


def segment_pages(
    pages: Sequence[SourcePage],
    classifier: PageClassifier | None = None,
    *,
    max_classified: int = MAX_CLASSIFIED_PAGES,
) -> list[Segment]:
    """Split a document's pages into invoice segments. Blank-only documents give []."""
    ordered = sorted(pages, key=lambda page: page.page_no)
    signals = [page_signals(page) for page in ordered]
    segments: list[_Open] = []
    current = _Open()
    classified = 0
    previous: tuple[SourcePage, PageSignals] | None = None

    for page, signal in zip(ordered, signals, strict=True):
        if previous is None or not _has_text(current):
            # Nothing in the segment yet but blank pages: this page belongs to it.
            starts, reason, sure = False, "first_page", True
        else:
            boundary, reason = decide(previous[1], current.numbers, signal)
            sure = boundary is not Boundary.UNSURE
            starts = boundary is Boundary.START
            if not sure:
                answer = None
                if classifier is not None and classified < max_classified:
                    classified += 1
                    answer = classifier(previous[0], page)
                if answer is None:
                    starts = default_for_unsure(previous[1], signal)
                    reason += ":default"
                else:
                    starts, sure = answer.starts_new_invoice, answer.sure
                    reason += ":llm"
        if not sure:
            current.uncertain = True  # its end (or its continuation) was guessed
        if starts:
            segments.append(current)
            current = _Open(uncertain=not sure)
        current.pages.append(page)
        current.numbers |= signal.invoice_numbers
        current.reasons.append(reason)
        previous = (page, signal)

    segments.append(current)
    return [
        Segment(tuple(seg.pages), seg.uncertain, tuple(seg.reasons))
        for seg in segments
        if any(page.text.strip() for page in seg.pages)
    ]


def _has_text(segment: _Open) -> bool:
    return any(page.text.strip() for page in segment.pages)
