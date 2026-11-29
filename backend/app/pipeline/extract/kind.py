"""What kind of record a segment is, read from its printed title (deterministic, no LLM).

A delivery challan ("Delivery Challan", "ডেলিভারি চালান") lists goods sent to a customer,
usually without prices: validation then expects no total or currency. Everything else is an
invoice.

A title is a short line near the top of the first page that names a challan. OCR of phone
photos misspells words ("Delirvery Challan"), so the word "challan" / "চালান" on such a
line is enough. Not a title: a reference to another document's number ("Challan No: 77"
on an invoice), or a Bangladeshi VAT "চালানপত্র" (Mushak 6.3), which carries amounts.
"""

import re
from collections.abc import Sequence
from typing import Final

from app.db.enums import DocumentKind
from app.pipeline.extract.invoice import SourcePage

TITLE_LINES: Final = 12  # a title sits in the first lines of the first page
TITLE_MAX_WORDS: Final = 5

_CHALLAN = re.compile(
    r"(?<![^\W_])(?:challan|চালান|transport\s+cl[ea]?[ea]?rance)(?![^\W\d_])", re.IGNORECASE
)
# "Challan No", "চালান নং", "challan #": a number label, not a title.
_NUMBER_LABEL = re.compile(r"(?:challan|চালান)\s*(?:no\b|number|num\b|nr\b|#|নং|নম্বর)", re.IGNORECASE)


def _is_challan_title(line: str) -> bool:
    words = line.split()
    return (
        0 < len(words) <= TITLE_MAX_WORDS
        and _CHALLAN.search(line) is not None
        and _NUMBER_LABEL.search(line) is None
    )


def detect_kind(pages: Sequence[SourcePage]) -> DocumentKind:
    if not pages:
        return DocumentKind.INVOICE
    first = sorted(pages, key=lambda page: page.page_no)[0]
    head = [line for line in first.text.splitlines() if line.strip()][:TITLE_LINES]
    if any(_is_challan_title(line) for line in head):
        return DocumentKind.DELIVERY_CHALLAN
    return DocumentKind.INVOICE
