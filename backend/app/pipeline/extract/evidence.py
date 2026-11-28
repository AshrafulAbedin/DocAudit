"""Evidence check: the hallucination guard (AGENTS.md rule 1, PLAN.md "Never invent values").

Every value the LLM returns comes with `{page, quote}`. A value is kept only if
  1. its quote is found in the segment's page text (exactly, or very nearly for longer
     quotes: the model may change spacing, case or typographic quotes), and
  2. the value itself is part of the quote, and
  3. the value also appears in the page text at that place (so a quote that "corrected"
     OCR text, "TOTAL 1,150.00" for "T0TAL 1,15O.00", can't carry a value that isn't
     printed).
Otherwise the value is set to null and an UNVERIFIED_EVIDENCE issue says why. Nothing is
looked up elsewhere to replace it.

Runs on the raw strings (before normalize.py), on the same text the model was given. The
character offsets of each matched quote are kept, so the review screen can highlight them.
"""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from rapidfuzz import fuzz

from app.pipeline.extract.invoice import SourcePage
from app.pipeline.extract.schema import (
    HEADER_FIELDS,
    LINE_ITEM_FIELDS,
    Evidence,
    ExtractedField,
    ExtractedLineItem,
    InvoiceFields,
)
from app.pipeline.validate.codes import FieldIssue, RuleCode

Reason = Literal["no_evidence", "quote_not_found", "value_not_in_quote", "value_not_in_source"]

EXACT_ONLY_BELOW: Final = 12  # shorter quotes ("10.00") match too much by fuzzy search
FUZZY_CUTOFF_SHORT: Final = 95.0  # quotes of 12-29 characters
FUZZY_CUTOFF: Final = 90.0  # quotes of 30+ characters
DESCRIPTION_CUTOFF: Final = 85.0  # line descriptions wrap and break across lines
SPAN_SLACK: Final = 8  # characters around a fuzzy match that may still belong to it

_MESSAGES: Final[dict[Reason, str]] = {
    "no_evidence": "No evidence was given for this value; it was removed",
    "quote_not_found": "The quoted text was not found in the document; the value was removed",
    "value_not_in_quote": "The value is not part of its quote; it was removed",
    "value_not_in_source": (
        "The value differs from the document text at the quoted place; it was removed"
    ),
}

# Look-alikes a model swaps in when copying text: typographic quotes and dashes, and the
# tag stand-in invoice.py puts into the text the model sees (it stands for "<").
_LOOKALIKES: Final = {
    chr(0x2018): "'",
    chr(0x2019): "'",
    chr(0x201C): '"',
    chr(0x201D): '"',
    chr(0x2013): "-",
    chr(0x2014): "-",
    chr(0x2212): "-",
    chr(0x2039): "<",
}


@dataclass(frozen=True, slots=True)
class EvidenceCheck:
    verified: bool
    reason: Reason | None  # None when verified
    page: int | None  # where the quote was found (can differ from the page the model named)
    start: int | None  # offsets of the quote in that page's text, for highlighting
    end: int | None
    score: float  # 100.0 = exact quote; 0.0 = not found


@dataclass(frozen=True, slots=True)
class VerifiedExtraction:
    fields: InvoiceFields  # unproven values set to null
    checks: Mapping[str, EvidenceCheck]  # "total", "line_items[0]", ...
    issues: tuple[FieldIssue, ...]


# --- text matching -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Text:
    """Text folded for comparison (NFKC, case, look-alikes, single spaces), with the
    original index of every character so matches map back for highlighting."""

    text: str
    offsets: tuple[int, ...]


def _fold(raw: str) -> _Text:
    chars: list[str] = []
    offsets: list[int] = []
    space_pending = False
    for index, ch in enumerate(raw):
        for out in unicodedata.normalize("NFKC", _LOOKALIKES.get(ch, ch)).casefold():
            out = _LOOKALIKES.get(out, out)
            if out.isspace():
                space_pending = bool(chars)
                continue
            if space_pending:
                chars.append(" ")
                offsets.append(index)
                space_pending = False
            chars.append(out)
            offsets.append(index)
    return _Text("".join(chars), tuple(offsets))


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


@dataclass(frozen=True, slots=True)
class _Match:
    page: int
    score: float
    start: int  # folded offsets in that page
    end: int


def _find_quote(quote: str, pages: Mapping[int, _Text], stated_page: int) -> _Match | None:
    needle = _fold(quote).text
    if not needle:
        return None
    order = [stated_page, *(p for p in pages if p != stated_page)]
    order = [p for p in order if p in pages]
    for page in order:
        at = pages[page].text.find(needle)
        if at >= 0:
            return _Match(page, 100.0, at, at + len(needle))
    if len(needle) < EXACT_ONLY_BELOW:
        return None
    cutoff = FUZZY_CUTOFF if len(needle) >= 30 else FUZZY_CUTOFF_SHORT
    best: _Match | None = None
    for page in order:  # the stated page wins ties
        found = fuzz.partial_ratio_alignment(needle, pages[page].text, score_cutoff=cutoff)
        if found is not None and (best is None or found.score > best.score):
            best = _Match(page, found.score, found.dest_start, found.dest_end)
    return best


def _contains(haystack: str, value: str) -> bool:
    """`value` appears in `haystack` (single spaces may come or go, "1, 240.00" OCR). A
    number must stand on its own: quantity "10" is not found in "100.00" or "1.10"."""
    chars = _compact(_fold(value).text)
    if not chars:
        return False
    pattern = r"\s?".join(re.escape(ch) for ch in chars)
    if chars[0].isdigit():
        pattern = r"(?<![0-9])(?<![0-9][.,])" + pattern
    if chars[-1].isdigit():
        pattern += r"(?![0-9])(?![.,][0-9])"
    return re.search(pattern, haystack) is not None


def _source_span(page: _Text, match: _Match) -> str:
    return page.text[max(0, match.start - SPAN_SLACK) : match.end + SPAN_SLACK]


def _check(match: _Match, page: _Text) -> EvidenceCheck:
    start = page.offsets[match.start]
    end = page.offsets[match.end - 1] + 1
    return EvidenceCheck(True, None, match.page, start, end, match.score)


def _failed(reason: Reason, match: _Match | None = None) -> EvidenceCheck:
    page = match.page if match else None
    score = match.score if match else 0.0
    return EvidenceCheck(False, reason, page, None, None, score)


# --- verification ------------------------------------------------------------------------


def _verify_value(
    value: str, evidence: Evidence | None, pages: Mapping[int, _Text]
) -> EvidenceCheck:
    if evidence is None:
        return _failed("no_evidence")
    match = _find_quote(evidence.quote, pages, evidence.page)
    if match is None:
        return _failed("quote_not_found")
    if not _contains(_fold(evidence.quote).text, value):
        return _failed("value_not_in_quote", match)
    if not _contains(_source_span(pages[match.page], match), value):
        return _failed("value_not_in_source", match)
    return _check(match, pages[match.page])


def _proven_evidence(evidence: Evidence, check: EvidenceCheck) -> Evidence:
    if check.page is not None and check.page != evidence.page:
        return Evidence(page=check.page, quote=evidence.quote)  # where it really is
    return evidence


def _description_found(description: str, span: str) -> bool:
    folded = _fold(description).text
    if _compact(folded) in _compact(span):
        return True
    return fuzz.partial_ratio(folded, span, score_cutoff=DESCRIPTION_CUTOFF) > 0


def _verify_line_item(
    item: ExtractedLineItem, index: int, pages: Mapping[int, _Text], issues: list[FieldIssue]
) -> tuple[ExtractedLineItem, EvidenceCheck | None]:
    values = {name: getattr(item, name) for name in LINE_ITEM_FIELDS}
    present = [name for name, value in values.items() if value is not None]
    if not present:
        return item, None

    def drop(names: Sequence[str], reason: Reason) -> None:
        for name in names:
            values[name] = None
            issues.append(
                FieldIssue(
                    f"line_items[{index}].{name}", RuleCode.UNVERIFIED_EVIDENCE, _MESSAGES[reason]
                )
            )

    if item.evidence is None:
        drop(present, "no_evidence")
        return item.model_copy(update={**values, "evidence": None, "confidence": 0.0}), (
            _failed("no_evidence")
        )
    match = _find_quote(item.evidence.quote, pages, item.evidence.page)
    if match is None:
        drop(present, "quote_not_found")
        return item.model_copy(update={**values, "evidence": None, "confidence": 0.0}), (
            _failed("quote_not_found")
        )

    quote = _fold(item.evidence.quote).text
    span = _source_span(pages[match.page], match)
    for name, value in list(values.items()):
        if value is None:
            continue
        if name == "description":
            found_in_quote = _description_found(value, quote)
            found_in_source = _description_found(value, span)
        else:
            found_in_quote, found_in_source = _contains(quote, value), _contains(span, value)
        if not found_in_quote:
            drop([name], "value_not_in_quote")
        elif not found_in_source:
            drop([name], "value_not_in_source")

    check = _check(match, pages[match.page])
    if all(value is None for value in values.values()):
        return item.model_copy(update={**values, "evidence": None, "confidence": 0.0}), check
    evidence = _proven_evidence(item.evidence, check)
    return item.model_copy(update={**values, "evidence": evidence}), check


def verify_evidence(fields: InvoiceFields, pages: Sequence[SourcePage]) -> VerifiedExtraction:
    """Check every value against the segment's pages; null the ones that can't be proven."""
    folded = {page.page_no: _fold(page.text) for page in pages}
    checks: dict[str, EvidenceCheck] = {}
    issues: list[FieldIssue] = []
    update: dict[str, object] = {}

    for name in HEADER_FIELDS:
        field: ExtractedField = getattr(fields, name)
        if field.value is None:
            continue
        check = _verify_value(field.value, field.evidence, folded)
        checks[name] = check
        if check.verified and field.evidence is not None:
            update[name] = field.model_copy(
                update={"evidence": _proven_evidence(field.evidence, check)}
            )
        else:
            update[name] = ExtractedField(value=None, confidence=0.0, evidence=None)
            reason = check.reason or "no_evidence"
            issues.append(FieldIssue(name, RuleCode.UNVERIFIED_EVIDENCE, _MESSAGES[reason]))

    items: list[ExtractedLineItem] = []
    for index, item in enumerate(fields.line_items):
        verified_item, item_check = _verify_line_item(item, index, folded, issues)
        items.append(verified_item)
        if item_check is not None:
            checks[f"line_items[{index}]"] = item_check
    update["line_items"] = items

    return VerifiedExtraction(
        fields=fields.model_copy(update=update), checks=checks, issues=tuple(issues)
    )
