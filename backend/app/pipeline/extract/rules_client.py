"""Free extraction without an LLM: label rules over the page text (`LLM_PROVIDER=rules`).

`RulesClient` implements `LLMClient`, so it stands where Claude stands and the rest of the
pipeline does not change: segmentation, the evidence check, normalizing and validation all
run as usual. It reads the same `<document><page ...>` block the model would get, and
answers with the same schema.

    "Total Due: 1,150.00 USD"         label and value on one line (any of ": = . | -" between)
    "VAT 15%: 150.00", "Tax (5%) 7.50" a rate between the label and the value is skipped
    "Invoice No: 42   Date: 1/3/26"   several labels on one line: each value ends at the next
    "Bill To:" / "Globex Corp"        a value on the line under its label
    "Subtotal  VAT  Total"            a row of labels over a row of values, paired in order
      "100.00  15.00  115.00"
    "Description  Qty  Price  Amount" a line-item table: rows under the header, until the
                                      totals start (columns read in the header's order, on
                                      either side of the description; one wrapped line joined)
    "মোট", "তারিখ", "চালান নং"            Bangla labels next to the English ones

What it never does (AGENTS.md rule 1): guess or compute. A field whose label isn't found is
null. Each value is a substring of the line it was read on, and that line is the evidence
quote, so evidence.py can prove every value against the page text like any model answer.
The only unlabelled read is the supplier (first line of the invoice that looks like a
name), and it is marked with the review threshold's confidence.

Known limits: labels it doesn't list, values placed by position only (a number in a box
with the label far away), descriptions that wrap onto more than two lines. Those fields come
back null and the invoice goes to review; it is a floor, not a model.
"""

import re
import time
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Any, Final

from app.db.enums import DocumentKind
from app.pipeline.extract.kind import detect_kind
from app.pipeline.extract.llm_client import (
    LLMClient,
    LLMRequest,
    LLMRequestError,
    LLMResult,
    LLMUsage,
)
from app.pipeline.extract.normalize import lookup_currency, parse_amount, parse_quantity
from app.pipeline.extract.schema import HEADER_FIELDS
from app.pipeline.extract.segment import default_for_unsure, page_signals

RULES_MODEL: Final = "rules-v1"  # stored as `invoices.model_name`; bump when rules change
MAX_LINE_CHARS: Final = 400  # longer "lines" are prose or a broken text layer: not read
STACK_LOOKAHEAD: Final = 2  # non-empty lines searched under a label for its value

# Confidence by how the value was found. The review threshold is 0.7 (validate/rules.py):
# a labelled value is above it, the unlabelled supplier guess sits exactly on it.
CONF_SPECIFIC: Final = 0.85  # "Invoice No", "Grand Total"
CONF_GENERIC: Final = 0.75  # "Invoice", "Date" (rank 1)
CONF_STACKED_PENALTY: Final = 0.05  # value on another line than its label
CONF_SUPPLIER_GUESS: Final = 0.7
CONF_ITEM: Final = 0.8
CONF_ITEM_PARTIAL: Final = 0.6  # fewer numbers than columns: only the amount is kept

MONEY_FIELDS: Final = frozenset({"subtotal", "tax", "discount", "shipping", "total"})
# Fields that show a page is an invoice; without one, no supplier is guessed.
INVOICE_EVIDENCE: Final = frozenset({"invoice_number", "invoice_date", "subtotal", "total"})
TEXT_FIELDS: Final = frozenset({"supplier_name", "customer_name"})
SKIP: Final = "_skip"  # labels that only stop shorter ones from matching ("Due Date")


# --- labels --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Label:
    field: str
    rank: int  # higher wins when several labels claim the same value
    pattern: re.Pattern[str]
    needs_colon: bool  # a weak word ("customer") is a label only when ":" follows it


def _label(field: str, rank: int, regex: str, *, needs_colon: bool = False) -> Label:
    # A space in `regex` allows one space or tab, or none ("SubTotal"). Not more: a wider
    # gap is a column break ("Sub Total  VAT" is two labels, not "Total VAT").
    body = regex.replace(" ", r"[ \t]?")
    # Not inside a word on either side ("Subtotal" holds no "total" label).
    pattern = re.compile(rf"(?<![^\W_]){body}(?![^\W\d_])", re.IGNORECASE)
    return Label(field, rank, pattern, needs_colon)


_NO = r"(?:number|num|nr|no|#)\.?"
LABELS: Final[tuple[Label, ...]] = (
    # invoice number
    _label("invoice_number", 3, rf"(?:tax )?invoice ?{_NO}"),
    _label("invoice_number", 3, rf"inv ?{_NO}"),
    _label("invoice_number", 3, rf"(?:bill|receipt|document|challan|memo|reference|ref) ?{_NO}"),
    _label("invoice_number", 3, rf"(?:credit|debit) note ?{_NO}"),
    _label("invoice_number", 3, r"(?:চালান|বিল|ইনভয়েস|রসিদ|মেমো) ?(?:নং|নম্বর)"),
    _label("invoice_number", 3, rf"(?:challan|delivery note) ?{_NO}"),
    _label("invoice_number", 1, r"নং"),  # "নং 101733" printed alone in a challan's header
    _label("invoice_number", 1, r"invoice"),
    # invoice date
    _label("invoice_date", 3, r"(?:invoice|bill|billing|issue|issued|document) date"),
    _label("invoice_date", 3, r"date (?:of )?(?:issue|invoice|issued)"),
    _label("invoice_date", 3, r"(?:চালানের |বিলের )?তারিখ"),
    _label("invoice_date", 2, r"(?:issued|dated)(?: on)?"),
    _label("invoice_date", 1, r"date"),
    # supplier and customer
    _label("supplier_name", 3, r"(?:supplier|vendor|seller)(?: name)?"),
    _label("supplier_name", 3, r"(?:sold|issued|billed) by"),
    _label("supplier_name", 3, r"bill(?:ed)? from"),
    _label("supplier_name", 1, r"from", needs_colon=True),
    _label("customer_name", 3, r"(?:bill(?:ed)?|sold|invoice[d]?) to"),
    _label("customer_name", 3, r"(?:customer|client|buyer)(?:'s)? name"),
    _label("customer_name", 3, r"(?:ক্রেতা|গ্রাহক)(?:র|ের)?(?: নাম)?"),
    _label("customer_name", 3, r"প্রাপকের ?নাম"),  # receiver's name
    _label("customer_name", 3, r"(?:receiver|consignee|recipient)(?:'s)?(?: name)?"),
    _label("supplier_name", 3, r"প্রেরকের ?নাম"),  # sender's name
    _label("supplier_name", 3, r"(?:বিক্রেতা|সরবরাহকারী)(?:র)?(?: নাম)?"),
    _label("supplier_name", 3, r"(?:sender|consignor)(?:'s)?(?: name)?"),
    _label("customer_name", 2, r"(?:customer|client|buyer)", needs_colon=True),
    _label("customer_name", 1, r"to", needs_colon=True),  # "To:" over the customer's name
    # amounts
    _label("subtotal", 3, r"sub(?:-| )total"),
    _label("subtotal", 3, r"net total"),
    _label(
        "subtotal", 3, r"(?:total|amount) (?:excl\.?|excluding|before|w/o|without) (?:vat|tax|gst)"
    ),
    _label("subtotal", 3, r"taxable (?:amount|value)"),
    _label("tax", 3, r"total (?:vat|tax|gst)"),
    _label("tax", 3, r"(?:vat|tax|gst|hst|sales tax) amount"),
    _label("tax", 3, r"sales tax"),
    _label("tax", 2, r"(?:vat|gst|hst|pst|tax|ভ্যাট|মূসক)"),
    _label("discount", 3, r"(?:less )?discount"),
    _label("discount", 3, r"(?:rebate|ছাড়|ডিসকাউন্ট)"),
    _label(
        "shipping",
        3,
        r"(?:shipping|delivery|freight|postage)(?: (?:&|and) (?:handling|packing))?"
        r"(?: (?:charges?|fees?|costs?))?",
    ),
    _label("shipping", 3, r"(?:carriage|handling)(?: (?:charges?|fees?))?"),
    _label("total", 5, r"grand total"),
    _label("total", 5, r"total (?:amount )?(?:due|payable|to pay)"),
    _label("total", 5, r"(?:amount|net) (?:due|payable)"),
    _label("total", 5, r"(?:invoice|bill) (?:total|amount)"),
    _label("total", 5, r"total amount"),
    _label("total", 5, r"total (?:incl\.?|including|inc\.?|with) (?:vat|tax|gst)"),
    _label("total", 5, r"(?:সর্বমোট|মোট (?:টাকা|প্রদেয়|বিল))"),
    _label("total", 3, r"(?:total|মোট)"),
    _label("total", 2, r"balance due"),
    _label("currency", 3, r"currency"),
    # words that contain a shorter label but are something else
    _label(SKIP, 9, r"(?:tax|commercial|proforma|pro-forma) invoice"),
    _label(SKIP, 9, rf"(?:vat|tax|gst|bin|tin|ein|abn) ?(?:reg(?:istration)?\.? )?(?:id|{_NO})"),
    _label(SKIP, 9, r"(?:vat|tax|gst) (?:registration|reg\.?)"),
    _label(
        SKIP,
        9,
        r"(?:due|delivery|order|ship|shipping|payment|supply|service|expiry|po|delivery note) date",
    ),
    _label(SKIP, 9, r"date (?:due|of (?:delivery|supply|order|payment))"),
    _label(SKIP, 9, r"(?:delivery|shipping|billing) address"),
    _label(SKIP, 9, r"ship(?:ped)? (?:to|via|from)"),
    _label(SKIP, 9, r"(?:pay(?:able)?|remit(?:tance)?|payment|deliver(?:ed|y)?|sen[dt]) to"),
    _label(
        SKIP, 9, rf"(?:order|po|purchase order|delivery note|customer|client|account|acct) ?{_NO}"
    ),
    _label(SKIP, 9, r"(?:customer|client|account) (?:id|code)"),
    _label(SKIP, 9, r"(?:page|sheet) total"),
    _label(SKIP, 9, r"total (?:pages?|qty|quantity|items?|units|hours|hrs|weight|pcs)"),
    _label(SKIP, 9, r"(?:carried|brought) forward"),
    _label(SKIP, 9, r"(?:amount|total) paid"),
    _label(SKIP, 9, r"(?:payment )?terms"),
    _label(SKIP, 9, r"tax rate"),
    # challan lines that are not the fields above (Bangla and English)
    _label(SKIP, 9, r"ঠিকানা"),  # address
    _label(SKIP, 9, r"(?:ট্রাক|গাড়ি|গাড়ী|ভ্যান) ?(?:নং|নম্বর)"),  # vehicle no.
    _label(SKIP, 9, r"(?:ড্রাইভারের|চালকের) ?নাম"),  # driver's name
    _label(SKIP, 9, r"(?:মোবাইল|ফোন)(?: ?(?:নং|নম্বর))?"),  # phone
    _label(SKIP, 9, r"(?:লাইসেন্স|অর্ডার|ক্রমিক|সিল|সিরিয়াল) ?(?:নং|নম্বর)"),
    _label(SKIP, 9, r"ডি[,.]? ?ও[.]? ?(?:নং|নম্বর)"),  # D.O. (delivery order) no.
    _label(SKIP, 9, rf"(?:truck|vehicle|lorry|d\.? ?o\.?|licen[cs]e|mobile|phone) ?{_NO}"),
    _label(SKIP, 9, r"driver(?:'s)?(?: name)?"),
    _label(SKIP, 9, r"invoice (?:period|month|type)"),
    _label(SKIP, 9, r"(?:bill|invoice) to (?:address|contact)"),
)

# Separators between a label and its value: "Total: 1", "Total = 1", "Total .... 1",
# "Total | 1". A "-" only when spaced ("Total - 1"); "-50.00" keeps its sign.
_SEPARATOR = re.compile(r"(?:[\s:=|*.\u2026\u0983]|[-\u2013](?=\s))*")
_TRAILING = re.compile(r"[\s|,;:\u0964]+$")  # not the Bangla colon: "Ltd." is written with it
_RATE = re.compile(r"\(?\s*@?\s*\d{1,2}(?:[.,]\d{1,3})?\s*%\s*\)?[\s:=]*")  # "15%:", "(7.5%)"
_PAREN_NOTE = re.compile(r"\([^()\d]{1,30}\)[\s:=]*")  # "(incl. VAT): "
_SPACE_GROUPED = re.compile(r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+,\d{1,2}")  # "1 150,00"

_CUR = r"(?:US\$|[A-Z]{1,2}\$|[$€£¥৳₹₨]|(?:Tk|TK|Rs|RS)\.?|(?:Taka|TAKA|taka|টাকা)|[A-Z]{3})"
_ISO_CODE = re.compile(r"(?<![A-Za-z])[A-Z]{3}(?![A-Za-z])")
_NUMBER = r"\d(?:[\d,.'\u2019]*\d)?"
# One amount as printed, with its currency and sign: "$1,250.00", "1.150,00 EUR", "(50.00)",
# "-50.00", "Tk. 1,00,000/-".
_AMOUNT = rf"(?:[(\-\u2212]\s?)?(?:{_CUR}\s?)?[\-\u2212]?{_NUMBER}(?:\s?{_CUR})?\)?(?:\s?/-)?"
_AMOUNT_TOKEN = re.compile(rf"(?<![\w.,]){_AMOUNT}(?![\w])")
_UNITS = (
    r"(?i:pcs?|nos?|units?|kgs?|g|ltrs?|l|m|hrs?|hours?|days?|ea|each|sets?|box(?:es)?"
    r"|pkts?|pairs?|কেজি|পিস|বান্ডেল|টন|ব্যাগ|গজ|ফুট|লিটার|সেট)"
)
_QUANTITY = rf"\d+(?:[.,]\d+)?(?:\s?{_UNITS}\.?)?"
_CURRENCY_MARK = re.compile(rf"(?<![A-Za-z]){_CUR}(?![A-Za-z])")

_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
_DATE = re.compile(
    r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+)?"
    r"(?P<date>\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"
    r"|\d{1,2}[-/.]\d{1,2}[-/.](?:\d{4}|\d{2})"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?[ \-/.]*{_MONTH}[ \-/.,]*(?:\d{{4}}|\d{{2}})"
    rf"|{_MONTH}[ \-/.]*\d{{1,2}}(?:st|nd|rd|th)?,?[ \-/.]*\d{{4}})"
    r"(?!\d)",
    re.IGNORECASE,
)
_INVOICE_NUMBER = re.compile(r"[A-Za-z\d][A-Za-z\d\-/_.]{0,39}")  # \d: Bangla too
_TITLE = re.compile(
    r"^\W*(?:(?:tax|commercial|proforma|pro-forma|vat)\s+)?"
    r"(?:invoice|bill|receipt|credit\s+note|debit\s+note|cash\s+memo|statement|quotation"
    r"|delivery\s+challan|challan|ইনভয়েস|চালান|বিল|রসিদ|ডেলিভারি\s*চালান|ডেলিভারী\s*চালান)\W*$",
    re.IGNORECASE,
)
_TITLE_SUFFIX = re.compile(
    r"\s*[-\u2013\u2014|:]\s*(?:tax\s+)?(?:invoice|bill|receipt|credit\s+note|debit\s+note)\s*$",
    re.IGNORECASE,
)
# Characters OCR leaves where it could not read (a "3" read as "]", a smudge as "~").
_OCR_JUNK: Final = frozenset("]|[{}~^`«»\\\u201c\u201d\u201e")
# Angle brackets (and the stand-ins invoice.py swaps them for) never occur in a name.
_NOT_IN_NAMES: Final = frozenset("<>\u2039\u203a")
_CONTACT = re.compile(r"@|www\.|https?:|\b(?:tel|phone|fax|mob(?:ile)?|e-?mail)\b", re.IGNORECASE)

# Line-item table header: a description column, then number columns.
_DESC_COLUMN = re.compile(
    r"(?<![^\W_])(?:description|item(?:s| name| description)?|particulars|products?|"
    r"services?|details|article|বিবরণ|পণ্য)(?![^\W\d_])",
    re.IGNORECASE,
)
_COLUMNS: Final = (  # searched in this order; each match is blanked before the next
    ("unit_price", r"unit ?price|unit ?cost|price|rate|cost|each|দর|মূল্য"),
    ("amount", r"line ?total|amount|total|net|value|টাকা|মোট"),
    ("quantity", r"qty|quantity|units?|hrs|hours|pcs|nos|পরিমাণ"),
)
_COLUMN_PATTERNS: Final = tuple(
    (name, re.compile(rf"(?<![^\W_])(?:{regex})\.?(?![^\W\d_])", re.IGNORECASE))
    for name, regex in _COLUMNS
)
# Number columns that are read past, not kept ("Adjust 0.00%", "Disc.", "VAT").
_OTHER_COLUMN = re.compile(
    r"(?<![^\W_])(?:adjust(?:ment)?s?|disc(?:ount)?|tax|vat|gst)\.?(?![^\W\d_])", re.IGNORECASE
)
# "#" first: \b never follows it ("#" and the space after it are both non-word characters).
_SERIAL_COLUMN = re.compile(
    r"^\s*(?:#|(?:sl|s/?n|sr|no|serial)\b|(?:ক্রমিক|ক্রঃ?|সিল|সিরিয়াল) ?(?:নং|নম্বর)?)\.?",
    re.IGNORECASE,
)
_SERIAL = r"(?:\d{1,3}[.)]?\s+)"
_OTHER_VALUE = r"(?:-?\d+(?:[.,]\d+)?\s?%|-)"
_MONEY_IN_TEXT = re.compile(r"\d[.,]\d{2}(?!\d)|\d\s?%|[$€£¥৳₹]\s?\d")


# --- page text -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Line:
    page: int
    text: str  # stripped
    start: int  # offset of `text` in the page text


@dataclass(frozen=True, slots=True)
class _Page:
    page_no: int
    text: str


_PAGE_BLOCK = re.compile(r'<page number="(\d+)">\n(.*?)\n</page>', re.DOTALL)


def _pages_from(user: str) -> list[_Page]:
    # invoice.render_document: the page text can't contain "</page>" (defuse_tags).
    return [_Page(int(number), text) for number, text in _PAGE_BLOCK.findall(user)]


def _lines(page: _Page) -> list[_Line]:
    lines: list[_Line] = []
    offset = 0
    for raw in page.text.split("\n"):
        stripped = raw.strip()
        if stripped and len(stripped) <= MAX_LINE_CHARS:
            lines.append(_Line(page.page_no, stripped, offset + raw.index(stripped)))
        offset += len(raw) + 1
    return lines


# --- finding labels ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Hit:
    label: Label
    start: int
    end: int


def _hits(text: str) -> list[_Hit]:
    """Labels on one line, left to right. Overlaps go to the longest (then highest rank):
    "Sub Total" is a subtotal, "Total incl. VAT" a total, "Due Date" no date at all."""
    found = [
        _Hit(label, match.start(), match.end())
        for label in LABELS
        for match in label.pattern.finditer(text)
    ]
    found.sort(key=lambda hit: (-(hit.end - hit.start), -hit.label.rank, hit.start))
    kept: list[_Hit] = []
    for hit in found:
        if all(hit.end <= other.start or hit.start >= other.end for other in kept):
            kept.append(hit)
    kept.sort(key=lambda hit: hit.start)
    return [hit for hit in kept if _is_label(text, hit) and not _in_brackets(text, hit.start)]


def _in_brackets(text: str, position: int) -> bool:
    """ "Total (incl. VAT): 115.00": the VAT there qualifies the total, it isn't a label."""
    before = text[:position]
    return before.count("(") > before.count(")")


def _is_label(text: str, hit: _Hit) -> bool:
    if not hit.label.needs_colon:
        return True
    rest = text[hit.end :].lstrip()
    # "Customer:" (or the Bangla colon "\u0983"), or "Customer" alone on its line.
    return rest.startswith((":", "\u0983")) or not rest


# --- reading values ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Value:
    start: int  # offsets in the searched text
    end: int


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    """Drop the separators before a value and the punctuation after it."""
    match = _SEPARATOR.match(text, start, end)
    start = match.end() if match else start
    trailing = _TRAILING.search(text, start, end)
    if trailing is not None:
        end = trailing.start()
    return start, max(start, end)


def _is_amount(raw: str) -> bool:
    if not any(ch.isdigit() for ch in raw):
        return False
    if re.search(r"\d\s+\d", raw) and not _SPACE_GROUPED.search(raw):
        return False  # "2 300.00" is two numbers, not 2300.00
    return parse_amount(raw).value is not None


def _money(text: str, start: int, end: int) -> _Value | None:
    start, end = _trim(text, start, end)
    for skip in (_RATE, _PAREN_NOTE):  # "VAT 15%: 150.00", "Total (incl. VAT): 115.00"
        if match := skip.match(text, start, end):
            start = match.end()
    if start < end and _is_amount(text[start:end]):
        return _Value(start, end)
    return None


def _date(text: str, start: int, end: int) -> _Value | None:
    start, end = _trim(text, start, end)
    match = _DATE.match(text, start, end)
    if match is None:
        return None
    return _Value(match.start("date"), match.end("date"))


def _number(text: str, start: int, end: int) -> _Value | None:
    start, end = _trim(text, start, end)
    match = _INVOICE_NUMBER.match(text, start, end)
    if match is None:
        return None
    raw = match[0].rstrip(".-/_")
    if not any(ch.isdigit() for ch in raw) or _DATE.fullmatch(raw):
        return None  # "Invoice Date", "Invoice 14/03/2024"
    if text[match.end() : match.end() + 1] in _OCR_JUNK:
        return None  # "10173]": a digit misread as a bracket, the number is incomplete
    return _Value(match.start(), match.start() + len(raw))


def _text(text: str, start: int, end: int) -> _Value | None:
    start, end = _trim(text, start, end)
    raw = text[start:end]
    if not re.search(r"[^\W\d_]", raw) or len(raw) > 120 or _is_amount(raw):
        return None
    if any(ch in _OCR_JUNK or ch in _NOT_IN_NAMES for ch in raw):
        return None  # "Al<smt— 17": handwriting OCR could not read, not a name
    return _Value(start, end)


def _currency(text: str, start: int, end: int) -> _Value | None:
    start, end = _trim(text, start, end)
    match = _CURRENCY_MARK.match(text, start, end)
    if match is None or lookup_currency(match[0]) is None:
        return None
    return _Value(match.start(), match.end())


Reader = Callable[[str, int, int], _Value | None]
_READERS: Final[dict[str, Reader]] = {
    "invoice_number": _number,
    "invoice_date": _date,
    "currency": _currency,
    **dict.fromkeys(MONEY_FIELDS, _money),
}


def _reader(field: str) -> Reader:
    return _READERS.get(field, _text)


# --- header fields -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Candidate:
    field: str
    rank: int
    value: str
    quote: str
    page: int
    order: int  # reading order in the segment
    confidence: float


def _confidence(rank: int, stacked: bool) -> float:
    base = CONF_SPECIFIC if rank >= 2 else CONF_GENERIC
    return round(base - (CONF_STACKED_PENALTY if stacked else 0.0), 2)


def _next_lines(lines: Sequence[_Line], index: int) -> Iterator[tuple[int, _Line]]:
    for offset in range(1, STACK_LOOKAHEAD + 1):
        if index + offset < len(lines) and lines[index + offset].page == lines[index].page:
            yield index + offset, lines[index + offset]


def _quote(page_text: str, first: _Line, last: _Line) -> str:
    return page_text[first.start : last.start + len(last.text)]


def _header_candidates(lines: Sequence[_Line], texts: dict[int, str]) -> list[_Candidate]:
    candidates: list[_Candidate] = []
    order = 0
    hits_by_line = [_hits(line.text) for line in lines]

    def add(field: str, rank: int, value: str, quote: str, page: int, stacked: bool) -> None:
        nonlocal order
        order += 1
        candidates.append(
            _Candidate(field, rank, value, quote, page, order, _confidence(rank, stacked))
        )

    for index, (line, hits) in enumerate(zip(lines, hits_by_line, strict=True)):
        if not hits:
            continue
        empty: list[_Hit] = []
        for position, hit in enumerate(hits):
            if hit.label.field == SKIP:
                continue
            end = hits[position + 1].start if position + 1 < len(hits) else len(line.text)
            found = _reader(hit.label.field)(line.text, hit.end, end)
            if found is not None:
                value = line.text[found.start : found.end]
                add(hit.label.field, hit.label.rank, value, line.text, line.page, False)
            else:
                rest_start, rest_end = _trim(line.text, hit.end, end)
                if rest_start == rest_end:  # nothing after the label: maybe underneath
                    empty.append(hit)
        if not empty:
            continue
        below = [(i, nxt) for i, nxt in _next_lines(lines, index) if not hits_by_line[i]]
        if not below:
            continue
        _, value_line = below[0]
        quote = _quote(texts[line.page], line, value_line)
        labelled = [hit for hit in hits if hit.label.field != SKIP]
        if len(empty) == 1 and empty[0] is labelled[-1]:
            # "Bill To:" / "Globex Corp"
            hit = empty[0]
            found = _reader(hit.label.field)(value_line.text, 0, len(value_line.text))
            if found is not None and (
                hit.label.field not in MONEY_FIELDS
                or len(_AMOUNT_TOKEN.findall(value_line.text)) == 1
            ):
                value = value_line.text[found.start : found.end]
                add(hit.label.field, hit.label.rank, value, quote, line.page, True)
        elif len(empty) >= 2 and len(empty) == len(labelled):
            # "Subtotal  VAT  Total" over "100.00  15.00  115.00"
            for hit, part in zip(empty, _row_values(value_line.text, empty), strict=False):
                found = _reader(hit.label.field)(value_line.text, *part)
                if found is not None:
                    value = value_line.text[found.start : found.end]
                    add(hit.label.field, hit.label.rank, value, quote, line.page, True)
    return candidates


def _row_values(text: str, hits: Sequence[_Hit]) -> list[tuple[int, int]]:
    """Split a row of values into one span per label, or nothing if the count differs."""
    if all(hit.label.field in MONEY_FIELDS for hit in hits):
        spans = [(m.start(), m.end()) for m in _AMOUNT_TOKEN.finditer(text)]
    else:  # text columns: only where the layout kept wide gaps
        spans = [(m.start(), m.end()) for m in re.finditer(r"\S+(?: \S+)*", text)]
    return spans if len(spans) == len(hits) else []


def _choose(candidates: Sequence[_Candidate]) -> dict[str, _Candidate]:
    chosen: dict[str, _Candidate] = {}
    for candidate in candidates:
        best = chosen.get(candidate.field)
        if best is None or candidate.rank > best.rank:
            chosen[candidate.field] = candidate
        elif candidate.rank == best.rank and candidate.field == "total":
            chosen[candidate.field] = candidate  # the last total of a segment is the final one
    return chosen


def _supplier_guess(lines: Sequence[_Line]) -> _Candidate | None:
    """No supplier label: the first line of the invoice that reads like a name."""
    first_page = lines[0].page if lines else None
    for line in lines[:4]:
        if line.page != first_page:
            break
        text = line.text
        if _TITLE.match(text) or _hits(text) or _CONTACT.search(text):
            continue
        if not _reads_like_a_name(text):
            continue
        name = _TITLE_SUFFIX.sub("", text).strip()
        if name:
            return _Candidate("supplier_name", 0, name, text, line.page, 0, CONF_SUPPLIER_GUESS)
    return None


def _reads_like_a_name(text: str) -> bool:
    """Not OCR noise ("oe S- o~", "re"): mostly letters, one real word, no stray symbols.
    Bangla vowel signs are marks, not letters, so they count with the letter they follow."""
    if len(text) > 80 or len(text.split()) > 8 or any(ch in _OCR_JUNK for ch in text):
        return False
    letters = sum(ch.isalpha() or unicodedata.category(ch).startswith("M") for ch in text)
    visible = sum(not ch.isspace() for ch in text)
    longest = max(
        (
            sum(ch.isalpha() or unicodedata.category(ch).startswith("M") for ch in w)
            for w in text.split()
        ),
        default=0,
    )
    return letters >= 0.7 * visible and longest >= 3


def _currency_from(chosen: dict[str, _Candidate], lines: Sequence[_Line]) -> _Candidate | None:
    """The currency printed with the total (or another amount): "Total: 1,150.00 USD".

    A symbol several currencies share ("$") is settled by a currency code printed elsewhere
    on the invoice ("All amounts in AUD"), when exactly one code there fits the symbol. That
    line is the evidence; nothing is inferred from addresses or countries.
    """
    for name in ("total", "subtotal", "tax", "shipping", "discount"):
        source = chosen.get(name)
        if source is None:
            continue
        for match in _CURRENCY_MARK.finditer(source.value):
            candidates = lookup_currency(match[0])
            if candidates is None:
                continue
            if len(candidates) > 1 and (code := _printed_code(lines, candidates)) is not None:
                return code
            return _Candidate(
                "currency",
                source.rank,
                match[0],
                source.quote,
                source.page,
                source.order,
                source.confidence,
            )
    return None


def _printed_code(lines: Sequence[_Line], candidates: tuple[str, ...]) -> _Candidate | None:
    found: dict[str, _Line] = {}
    for line in lines:
        for match in _ISO_CODE.finditer(line.text):
            if match[0] in candidates:
                found.setdefault(match[0], line)
    if len(found) != 1:
        return None  # none printed, or several that disagree: normalizing flags the symbol
    (code, line), *_ = found.items()
    return _Candidate("currency", 3, code, line.text, line.page, 0, CONF_SPECIFIC)


# --- line items ----------------------------------------------------------------------------


VALUE_COLUMNS: Final = ("quantity", "unit_price", "amount")


@dataclass(frozen=True, slots=True)
class _Table:
    before: tuple[str, ...]  # number columns printed before the description ("Qty  Item")
    after: tuple[str, ...]  # and after it, in printed order; "other" columns are read past
    full: re.Pattern[str]  # a row with every column
    partial: tuple[re.Pattern[str], ...]  # fewer numbers: only the last column is kept


def _table(text: str) -> _Table | None:
    """A line-item header: a description column and number columns on either side of it."""
    desc = _DESC_COLUMN.search(text)
    if desc is None:
        return None
    masked = text[: desc.start()] + " " * (desc.end() - desc.start()) + text[desc.end() :]
    positions: list[tuple[int, str]] = []
    for name, pattern in _COLUMN_PATTERNS:
        if (match := pattern.search(masked)) is not None:
            positions.append((match.start(), name))
            masked = masked[: match.start()] + " " * len(match[0]) + masked[match.end() :]
    values = [name for _, name in positions]
    if not values or values == ["quantity"] or values == ["unit_price"]:
        return None  # no amount to read
    positions += [(match.start(), "other") for match in _OTHER_COLUMN.finditer(masked)]
    positions.sort()
    before = tuple(name for at, name in positions if at < desc.start())
    after = tuple(name for at, name in positions if at > desc.start())
    serial = bool(_SERIAL_COLUMN.match(text[: desc.start()]))
    full = _row_pattern(before, after, serial)
    partial = tuple(
        _row_pattern((), after[len(after) - k :], serial) for k in range(len(after) - 1, 0, -1)
    )
    return _Table(before, after, full, partial)


def _token(name: str) -> str:
    if name == "quantity":
        return _QUANTITY
    if name == "other":
        return rf"(?:{_AMOUNT}|{_OTHER_VALUE})"
    return _AMOUNT


def _row_pattern(before: Sequence[str], after: Sequence[str], serial: bool) -> re.Pattern[str]:
    # Group names: the column name, or other<i> for columns that are read past.
    def group(index: int, name: str) -> str:
        return f"other{index}" if name == "other" else name

    lead = f"{_SERIAL}?" if serial else ""
    head = "".join(rf"(?P<{group(i, name)}>{_token(name)})\s+" for i, name in enumerate(before))
    tail = "".join(
        rf"\s+(?P<{group(len(before) + i, name)}>{_token(name)})" for i, name in enumerate(after)
    )
    return re.compile(rf"^{lead}{head}(?P<description>.*?[^\W\d_].*?){tail}\s*$")


def _item(table: _Table, text: str, page: int, quote: str) -> dict[str, Any] | None:
    for pattern in (table.full, *table.partial):
        match = pattern.match(text)
        if match is None:
            continue
        values = {name: match.groupdict().get(name) for name in VALUE_COLUMNS}
        description = _TRAILING.sub("", match["description"]).strip()
        partial = pattern is not table.full
        if partial:
            # Fewer numbers than columns: which is which is a guess, so only the rightmost
            # (the line amount) is kept, and only if the description holds no numbers that
            # look like the missing ones ("... $85.00 0.00%" means the row was misread).
            last = table.after[-1] if table.after else None
            if last not in VALUE_COLUMNS or _MONEY_IN_TEXT.search(description):
                continue
            values = {name: (raw if name == last else None) for name, raw in values.items()}
        if values["quantity"] is not None and parse_quantity(values["quantity"]).value is None:
            continue
        if any(
            values[name] is not None and not _is_amount(str(values[name]))
            for name in ("unit_price", "amount")
        ):
            continue
        return {
            "description": description,
            **values,
            "confidence": CONF_ITEM_PARTIAL if partial else CONF_ITEM,
            "evidence": {"page": page, "quote": quote},
        }
    return None


def _ends_table(line: _Line) -> bool:
    """The totals block starts: a money label ("Subtotal", or "Page total") with an amount."""
    hits = _hits(line.text)
    for position, hit in enumerate(hits):
        if hit.label.field in MONEY_FIELDS or hit.label.field == SKIP:
            end = hits[position + 1].start if position + 1 < len(hits) else len(line.text)
            if _money(line.text, hit.end, end) is not None:
                return True
    return False


def _header(line: _Line) -> _Table | None:
    return None if re.search(r"\d", line.text) else _table(line.text)


def _line_items(lines: Sequence[_Line], texts: dict[int, str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    table: _Table | None = None
    skip = False
    for index, line in enumerate(lines):
        if skip:
            skip = False
            continue
        if (header := _header(line)) is not None:
            table = header  # also a header repeated on the next page
            continue
        if table is None:
            continue
        if _ends_table(line):
            table = None
            continue
        if (item := _item(table, line.text, line.page, line.text)) is not None:
            items.append(item)
            continue
        # A description that wraps: "1.00  Web Design" / "Sample text...  $85.00  $85.00".
        # Only a complete row is accepted across two lines.
        nxt = lines[index + 1] if index + 1 < len(lines) else None
        if nxt is None or nxt.page != line.page or _header(nxt) or _ends_table(nxt):
            continue
        joined = _item(
            replace(table, partial=()),
            f"{line.text} {nxt.text}",
            line.page,
            _quote(texts[line.page], line, nxt),
        )
        if joined is not None:
            items.append(joined)
            skip = True
    return items


# --- the client ----------------------------------------------------------------------------


def _null() -> dict[str, Any]:
    return {"value": None, "confidence": 0.0, "evidence": None}


def extract_fields(pages: Sequence[_Page]) -> dict[str, Any]:
    """The invoice extraction reply (schema.INVOICE_SCHEMA) for one segment's pages."""
    lines = [line for page in pages for line in _lines(page)]
    texts = {page.page_no: page.text for page in pages}
    chosen = _choose(_header_candidates(lines, texts))
    # The unlabelled supplier guess only completes an invoice: on a page with no invoice
    # number, date or amount (a photo, a letter, OCR noise) it would invent one.
    looks_like_invoice = bool(chosen.keys() & INVOICE_EVIDENCE)
    # A challan's letterhead is often the carrier; its sender has a label of its own.
    is_challan = detect_kind(pages) is DocumentKind.DELIVERY_CHALLAN
    if (
        looks_like_invoice
        and not is_challan
        and "supplier_name" not in chosen
        and (guess := _supplier_guess(lines)) is not None
    ):
        chosen["supplier_name"] = guess
    if "currency" not in chosen and (currency := _currency_from(chosen, lines)) is not None:
        chosen["currency"] = currency

    reply: dict[str, Any] = {name: _null() for name in HEADER_FIELDS}
    for name, candidate in chosen.items():
        reply[name] = {
            "value": candidate.value,
            "confidence": candidate.confidence,
            "evidence": {"page": candidate.page, "quote": candidate.quote},
        }
    reply["line_items"] = _line_items(lines, texts)
    reply["warnings"] = []
    return reply


_CLASSIFY_BLOCK = re.compile(
    r"<previous_page>\n(?P<previous>.*?)\n</previous_page>\n<page>\n(?P<page>.*?)\n</page>",
    re.DOTALL,
)


def classify(user: str) -> dict[str, Any]:
    """Unsure page boundary: the segmenter's own default, marked unsure (so the segment
    still gets its SEGMENTATION_UNCERTAIN warning)."""
    match = _CLASSIFY_BLOCK.search(user)
    if match is None:
        return {"starts_new_invoice": False, "confidence": 0.0}
    previous = page_signals(_Page(1, match["previous"]))
    page = page_signals(_Page(2, match["page"]))
    return {"starts_new_invoice": default_for_unsure(previous, page), "confidence": 0.5}


class RulesClient(LLMClient):
    """Answers the pipeline's three request kinds without a model (see module docstring)."""

    def complete_json(self, request: LLMRequest) -> LLMResult:
        started = time.perf_counter()
        if request.purpose.startswith("extract_invoice"):
            data = extract_fields(_pages_from(request.user))
        elif request.purpose.startswith("classify_page"):
            data = classify(request.user)
        elif request.purpose.startswith("map_columns"):
            data = {"columns": []}  # the synonym and fuzzy header matching already ran
        else:
            raise LLMRequestError(f"The rules extractor has no answer for {request.purpose!r}")
        return LLMResult(
            data=data,
            model=RULES_MODEL,
            usage=LLMUsage(),
            stop_reason="end_turn",
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
        )
