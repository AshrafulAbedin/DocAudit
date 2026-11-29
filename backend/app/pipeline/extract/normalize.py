"""Turn values copied as printed ("1.234,50", "14/03/2024", "$") into typed values.

Deterministic and strict: a value is converted only when its meaning is certain, or when the
document itself settles it (other amounts show which separator is the decimal one, another
date shows day-first order). Anything else is reported as an `Issue` for review, never
guessed silently (AGENTS.md rule 1). Nothing here fixes or computes a value: OCR noise like
"1,240.0O" is INVALID_NUMBER, not 1240.00.

    amounts    "1,234.56" "1.234,56" "1 234,56" "1'234.56" "1,23,456.78" "(150.00)" "150.00-"
               "-$150" "USD 1,240.00" "1.240,00 €" "150.00 CR"  →  Decimal, sign kept
    dates      "14/03/2024" "03-14-24" "2024-03-14" "14.03.2024" "14 March 2024"
               "Mar 14, 2024" "Thursday, 14th of March 2024" "14-Mar-24"  →  date
               Bangladeshi taka: "Tk. 1,00,000/-" "৳ 5,000.00" "BDT 12,500.00 only" "5000/="
    currency   "USD" "€" "Tk" "Taka" "US$" "৳"  →  ISO-4217 code; "$" alone has many candidates

Digits: Bangla digits (U+09E6-U+09EF), and decimal digits of any other script, are read as the ASCII
digits they stand for (Bangla "1,00,000" → 100000; owner's decision 2026-11-28, for Bangladeshi
challans and bills). Full-width digits are folded too. The raw value keeps the printed
digits. Month names are English only.

Why not dateparser: it fills a missing day or year from today's date and accepts relative
dates ("yesterday"), which would invent values.

`discount` keeps its printed sign ("-50.00" stays negative); the rules use its magnitude.
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final, Literal

from app.pipeline.extract.schema import InvoiceFields
from app.pipeline.validate.codes import FieldIssue, RuleCode

DateOrder = Literal["DMY", "MDY"]
Separator = Literal[".", ","]

MAX_ABS_AMOUNT: Final = Decimal("1e14")  # NUMERIC(18,4): 14 digits before the point
MIN_YEAR, MAX_YEAR = 1900, 2100
TWO_DIGIT_YEAR_PIVOT = 70  # "24" → 2024, "85" → 1985


@dataclass(frozen=True, slots=True)
class Issue:
    code: RuleCode
    message: str  # generic, never the document's text (that goes in validation `actual`)
    candidates: tuple[str, ...] = ()  # the readings a reviewer can choose between


@dataclass(frozen=True, slots=True)
class Parsed[T]:
    value: T | None
    issue: Issue | None = None


# --- numbers -----------------------------------------------------------------------------

_MINUS_SIGNS: Final = "-" + chr(0x2212) + chr(0x2013)  # hyphen-minus, minus sign, en dash
_APOSTROPHE: Final = chr(0x2019)  # right single quote, a Swiss thousands separator
# A leading separator (".50") counts only if no letter precedes it: "Tk.5000" is Tk + 5000.
_CORE = re.compile(r"(?:(?<![^\W\d_])[.,])?\d(?:[\d.,' " + _APOSTROPHE + r"]*\d)?")
_CREDIT = re.compile(r"(?<![A-Za-z])(?P<kind>CR|DR)\.?$", re.IGNORECASE)  # not in "SCR"
_LEADING_NUMBER = re.compile(r"[(+" + re.escape(_MINUS_SIGNS) + r"]?\s*[.,]?\d")
_UNIT_WORD = re.compile(r"[^\W\d_]{1,12}\.?")  # "pcs", "kg", "hrs", "Stk."
_WESTERN_GROUPS = re.compile(r"\d{1,3}(?:X\d{3})+")  # X = the group separator
_INDIAN_GROUPS = re.compile(r"\d{1,2}(?:X\d{2})*X\d{3}")  # lakh/crore: "1,00,000"
# South Asian "no paise" mark right after the number: "5,000/-", "5000/=", "5,000=/=".
_NO_FRACTION_MARK = re.compile(r"(?<=[0-9])\s*=?/\s*[-=]")
_ONLY = re.compile(r"\s+only\.?$", re.IGNORECASE)  # "Tk. 12,500.00 only"


_DIGITS: Final = {
    cp: str(unicodedata.decimal(chr(cp)))
    for cp in range(0x80, 0x1FBFA)
    if chr(cp).isdecimal() and unicodedata.decimal(chr(cp), None) is not None
}


def _has_foreign_digits(text: str) -> bool:
    return any(ch.isdigit() and not ch.isascii() for ch in text)


@dataclass(frozen=True, slots=True)
class _Split:
    negative: bool
    core: str  # digits and separators only
    marks: tuple[str, ...]  # text before/after the number (currency, unit), stripped


def _clean(raw: str) -> str:
    # NFKC: no-break and thin spaces → space, full-width digits → ASCII, "￥" → "¥".
    # Then every other script's decimal digits (Bangla U+09E6-U+09EF ...) → ASCII.
    text = unicodedata.normalize("NFKC", raw).strip()
    return text.translate(_DIGITS) if not text.isascii() else text


def _split_number(raw: str) -> _Split | None:
    """Separate sign, number and surrounding text. A value with two negative markers
    ("(-150.00)", "-150.00 CR") is contradictory and not read at all."""
    text = _clean(raw)
    if _has_foreign_digits(text):
        return None  # English only: ASCII digits
    text = _NO_FRACTION_MARK.sub("", _ONLY.sub("", text))
    negatives = 0
    if text.startswith("(") and text.endswith(")"):
        negatives += 1
        text = text[1:-1].strip()
    if credit := _CREDIT.search(text):
        negatives += int(credit["kind"].upper() == "CR")
        text = text[: credit.start()].rstrip()
    match = _CORE.search(text)
    if match is None:
        return None
    before, after = text[: match.start()], text[match.end() :].strip()
    if any(ch.isdigit() for ch in after):
        return None  # two numbers ("10 x 5", "1,240.00 1,250.00"): not one value
    trailing_minus = after in tuple(_MINUS_SIGNS)
    negatives += sum(ch in _MINUS_SIGNS for ch in before) + int(trailing_minus)
    if negatives > 1:
        return None
    before = "".join(ch for ch in before if ch not in _MINUS_SIGNS and ch != "+").strip()
    marks = tuple(mark for mark in (before, "" if trailing_minus else after) if mark)
    return _Split(negative=negatives == 1, core=match.group(), marks=marks)


def _valid_grouping(integer: str, separator: str) -> bool:
    if separator not in integer:
        return integer.isdigit()
    pattern = integer.replace(separator, "X")
    return bool(_WESTERN_GROUPS.fullmatch(pattern) or _INDIAN_GROUPS.fullmatch(pattern))


def _group_separators(text: str) -> set[str]:
    return {ch for ch in text if not ch.isdigit()}


def _to_decimal(integer: str, fraction: str) -> Decimal | None:
    groupers = _group_separators(integer)
    if len(groupers) > 1:
        return None  # "1.234 567": mixed grouping
    if groupers and not _valid_grouping(integer, groupers.pop()):
        return None
    if fraction and not fraction.isdigit():
        return None
    digits = "".join(ch for ch in integer if ch.isdigit()) or "0"
    return Decimal(f"{digits}.{fraction}" if fraction else digits)


def _as_separator(ch: str) -> Separator:
    return "." if ch == "." else ","


def _decimal_evidence(core: str) -> Separator | None:
    """Which character is the decimal separator, if this one number proves it."""
    points = [ch for ch in core if ch in ".,"]
    if not points:
        return None
    if len(set(points)) == 2:  # "1,234.56": the last one is the decimal separator
        return _as_separator(points[-1])
    sep = points[0]
    if len(points) > 1:  # "1.234.567": a repeated separator groups, so the other is decimal
        return _as_separator("," if sep == "." else ".")
    integer, fraction = core.split(sep)
    could_group = (
        len(fraction) == 3
        and integer.isdigit()
        and len(integer) <= 3
        and not integer.startswith("0")  # "0.500" is not five hundred
    )
    return None if could_group else _as_separator(sep)  # None: "1,234" / "1.234"


def _parse_core(core: str, decimal_hint: Separator | None) -> Parsed[Decimal]:
    invalid: Parsed[Decimal] = Parsed(None, Issue(RuleCode.INVALID_NUMBER, "Not a readable number"))
    points = [ch for ch in core if ch in ".,"]
    evidence = _decimal_evidence(core)
    if not points or (evidence is not None and evidence not in core):
        value = _to_decimal(core, "")  # whole number, maybe grouped: "1.234.567"
        return Parsed(value) if value is not None else invalid
    if evidence is not None:
        if core.count(evidence) > 1:
            return invalid  # "1,234.567.89"
        integer, fraction = core.rsplit(evidence, 1)
        if not fraction:
            return invalid  # "100." / "1,000,": a trailing separator is not a number
        value = _to_decimal(integer, fraction)
        return Parsed(value) if value is not None else invalid

    # One separator followed by exactly three digits: thousands or decimals?
    sep = points[0]
    integer, fraction = core.split(sep)
    as_grouped = _to_decimal(core, "")
    as_decimal = _to_decimal(integer, fraction)
    if as_grouped is None or as_decimal is None:
        return invalid
    if decimal_hint == sep:
        return Parsed(as_decimal)
    if decimal_hint is not None:
        return Parsed(as_grouped)
    return Parsed(
        as_grouped,
        Issue(
            RuleCode.AMBIGUOUS_NUMBER,
            "Separator could mean thousands or decimals; read as thousands",
            candidates=(str(as_grouped), str(as_decimal)),
        ),
    )


def _finish(parsed: Parsed[Decimal], negative: bool) -> Parsed[Decimal]:
    if parsed.value is None:
        return parsed
    value = -parsed.value if negative else parsed.value
    if abs(value) >= MAX_ABS_AMOUNT:
        return Parsed(None, Issue(RuleCode.INVALID_NUMBER, "Number too large to be an amount"))
    return Parsed(value, parsed.issue)


def infer_decimal_separator(raws: Iterable[str | None]) -> Separator | None:
    """The decimal separator the document uses, if its numbers agree on one."""
    seen: set[Separator] = set()
    for raw in raws:
        if raw and (split := _split_number(raw)) is not None:
            evidence = _decimal_evidence(split.core)
            if evidence is not None:
                seen.add(evidence)
    return seen.pop() if len(seen) == 1 else None


def parse_amount(raw: str | None, *, decimal_hint: Separator | None = None) -> Parsed[Decimal]:
    """A money amount. Text around the number must be a currency code or symbol."""
    if raw is None or not raw.strip():
        return Parsed(None)
    split = _split_number(raw)
    if split is None or any(lookup_currency(mark) is None for mark in split.marks):
        return Parsed(None, Issue(RuleCode.INVALID_NUMBER, "Not a readable amount"))
    return _finish(_parse_core(split.core, decimal_hint), split.negative)


def parse_quantity(raw: str | None, *, decimal_hint: Separator | None = None) -> Parsed[Decimal]:
    """A quantity. A unit word may follow the number ("10 pcs"); nothing may precede it."""
    if raw is None or not raw.strip():
        return Parsed(None)
    split = _split_number(raw)
    if split is None or not _quantity_marks_ok(raw, split):
        return Parsed(None, Issue(RuleCode.INVALID_NUMBER, "Not a readable quantity"))
    return _finish(_parse_core(split.core, decimal_hint), split.negative)


def _quantity_marks_ok(raw: str, split: _Split) -> bool:
    if not split.marks:
        return True
    text = _clean(raw)
    starts_with_number = bool(_LEADING_NUMBER.match(text))
    return (
        starts_with_number and len(split.marks) == 1 and bool(_UNIT_WORD.fullmatch(split.marks[0]))
    )


def currency_marks(raw: str | None) -> tuple[str, ...]:
    """Currency text printed with an amount ("USD 1,240.00" → ("USD",))."""
    if not raw or (split := _split_number(raw)) is None:
        return ()
    return tuple(mark for mark in split.marks if lookup_currency(mark) is not None)


# --- currency ----------------------------------------------------------------------------

# Active ISO-4217 currencies, plus codes withdrawn recently enough to appear on invoices still
# under audit (BGN, HRK, ANG, SLL, CUC, ZWL). Fund, metal and test codes are left out.
ISO_4217: Final = frozenset(
    """
    AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN
    BWP BYN BZD CAD CDF CHF CLP CNY COP CRC CUC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR
    FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL HRK HTG HUF IDR ILS INR IQD IRR ISK JMD
    JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK
    MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN
    PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SLL SOS SRD SSP STN SVC SYP SZL
    THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD UYU UZS VED VES VND VUV WST XAF XCD XCG
    XOF XPF YER ZAR ZMW ZWG ZWL
    """.split()  # noqa: SIM905 (a word list reads better than 170 quoted strings)
)

_DOLLAR_COUNTRIES: Final = ("USD", "CAD", "AUD", "NZD", "SGD", "HKD", "MXN", "TWD")
_RUPEE_COUNTRIES: Final = ("INR", "PKR", "LKR", "NPR")
_KRONA_COUNTRIES: Final = ("SEK", "NOK", "DKK", "ISK")

# Keys are upper-case with dots and spaces removed (see `_currency_key`).
_CURRENCY_TOKENS: Final[dict[str, tuple[str, ...]]] = {
    "$": _DOLLAR_COUNTRIES,
    "DOLLAR": _DOLLAR_COUNTRIES,
    "DOLLARS": _DOLLAR_COUNTRIES,
    "US$": ("USD",),
    "USD$": ("USD",),
    "A$": ("AUD",),
    "AU$": ("AUD",),
    "C$": ("CAD",),
    "CA$": ("CAD",),
    "NZ$": ("NZD",),
    "HK$": ("HKD",),
    "S$": ("SGD",),
    "SG$": ("SGD",),
    "R$": ("BRL",),
    "MX$": ("MXN",),
    "NT$": ("TWD",),
    "€": ("EUR",),
    "EURO": ("EUR",),
    "EUROS": ("EUR",),
    "£": ("GBP",),
    "¥": ("JPY", "CNY"),
    "円": ("JPY",),
    "YEN": ("JPY",),
    "元": ("CNY",),
    "RMB": ("CNY",),
    "YUAN": ("CNY",),
    "৳": ("BDT",),
    "TK": ("BDT",),
    "TAKA": ("BDT",),
    "টাকা": ("BDT",),  # "taka" in Bangla
    "₹": ("INR",),
    "₨": _RUPEE_COUNTRIES,
    "RS": _RUPEE_COUNTRIES,
    "RUPEE": _RUPEE_COUNTRIES,
    "RUPEES": _RUPEE_COUNTRIES,
    "₽": ("RUB",),
    "₩": ("KRW",),
    "₺": ("TRY",),
    "₫": ("VND",),
    "₱": ("PHP",),
    "₦": ("NGN",),
    "₪": ("ILS",),
    "฿": ("THB",),
    "₴": ("UAH",),
    "₸": ("KZT",),
    "₼": ("AZN",),
    "₾": ("GEL",),
    "₵": ("GHS",),
    "ZŁ": ("PLN",),
    "KČ": ("CZK",),
    "FT": ("HUF",),
    "LEI": ("RON",),
    "KR": _KRONA_COUNTRIES,
    "FR": ("CHF",),
    "SFR": ("CHF",),
    "RM": ("MYR",),
    "RP": ("IDR",),
    "SR": ("SAR",),
    "QR": ("QAR",),
    "KSH": ("KES",),
    "E£": ("EGP",),
    "LE": ("EGP",),
    "DH": ("AED", "MAD"),
    "DHS": ("AED", "MAD"),
}


def _currency_key(raw: str) -> str:
    return re.sub(r"[.\s]", "", _clean(raw)).upper()


def lookup_currency(raw: str) -> tuple[str, ...] | None:
    """ISO codes this printed currency can mean, or None if it isn't a known currency."""
    key = _currency_key(raw)
    if key in ISO_4217:
        return (key,)
    return _CURRENCY_TOKENS.get(key)


def parse_currency_defaults(text: str) -> dict[str, str]:
    """`CURRENCY_DEFAULTS` ("$=USD, ¥=JPY") as {symbol key: ISO code}. Raises ValueError for
    an unknown symbol, or a code the symbol can't mean ("$=EUR")."""
    defaults: dict[str, str] = {}
    for entry in text.split(","):
        if not entry.strip():
            continue
        symbol, sep, code = entry.partition("=")
        candidates = lookup_currency(symbol) if symbol.strip() else None
        code = code.strip().upper()
        if not sep or candidates is None:
            raise ValueError(f"not a currency symbol: {symbol.strip()!r}")
        if code not in candidates:
            raise ValueError(f"{symbol.strip()!r} can't mean {code!r} (it can mean {candidates})")
        defaults[_currency_key(symbol)] = code
    return defaults


def normalize_currency(
    raw: str | None,
    amount_marks: Sequence[str] = (),
    defaults: Mapping[str, str] | None = None,
) -> Parsed[str]:
    """The ISO code for the printed currency. Currency text printed with the amounts can
    settle an ambiguous symbol ("$" + "USD 1,240.00" → USD) or reveal a conflict.

    `defaults` (from CURRENCY_DEFAULTS): what a shared symbol means when nothing printed
    settles it. The code is then stored, flagged AMBIGUOUS_CURRENCY with the alternatives,
    like an ambiguous date read in the default order."""
    if raw is None or not raw.strip():
        return Parsed(None)
    candidates = lookup_currency(raw)
    if candidates is None:
        return Parsed(None, Issue(RuleCode.UNKNOWN_CURRENCY, "Not a known currency"))
    possible = list(candidates)
    for mark in amount_marks:
        mark_candidates = lookup_currency(mark) or ()
        narrowed = [code for code in possible if code in mark_candidates]
        if not narrowed:
            return Parsed(
                None,
                Issue(
                    RuleCode.UNKNOWN_CURRENCY,
                    "Amounts are printed in a different currency",
                    candidates=tuple(dict.fromkeys([*possible, *mark_candidates])),
                ),
            )
        possible = narrowed
    if len(possible) == 1:
        return Parsed(possible[0])
    default = (defaults or {}).get(_currency_key(raw))
    if default in possible:
        others = [code for code in possible if code != default]
        return Parsed(
            default,
            Issue(
                RuleCode.AMBIGUOUS_CURRENCY,
                f"Read as {default}, the configured default for this symbol",
                candidates=(default, *others),
            ),
        )
    return Parsed(
        None,
        Issue(
            RuleCode.UNKNOWN_CURRENCY,
            "Currency symbol is used by several currencies",
            candidates=tuple(possible),
        ),
    )


# --- dates -------------------------------------------------------------------------------

_MONTHS: Final = {
    name: number
    for number, names in enumerate(
        [
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ],
        start=1,
    )
    for name in names
}
_WEEKDAY = re.compile(
    r"^(?:mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(?:day|sday|nesday|rsday|urday)?\.?,?\s+"
)
_TIME = re.compile(
    r"(?:[\st,]+|^)\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*(?:[ap]\.?m\.?)?"
    r"\s*(?:z|[+-]\d{2}:?\d{2})?$"
)
_ORDINAL = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\b")
_ISO = re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")
_NUMERIC = re.compile(r"(\d{1,2})([-/.])(\d{1,2})\2(\d{4}|\d{2})")
_DAY_MONTH_YEAR = re.compile(r"(\d{1,2})[-/.\s]*([a-z]+)\.?[-/.\s]*(\d{4}|\d{2})")
_MONTH_DAY_YEAR = re.compile(r"([a-z]+)\.?[-/.\s]*(\d{1,2})[-/.\s]+(\d{4}|\d{2})")
_YEAR_MONTH_DAY = re.compile(r"(\d{4})[-/.\s]*([a-z]+)\.?[-/.\s]*(\d{1,2})")

_INVALID_DATE: Final[Parsed[date]] = Parsed(
    None, Issue(RuleCode.INVALID_DATE, "Not a readable date")
)


def _date_text(raw: str) -> str:
    text = _clean(raw).lower()
    text = _WEEKDAY.sub("", text)
    text = _TIME.sub("", text).strip()
    text = _ORDINAL.sub(r"\1", text)
    text = re.sub(r"\bof\b", " ", text)
    text = text.replace(",", " ")
    return re.sub(r"\s+", " ", text).strip()


def _year(text: str) -> int:
    year = int(text)
    if len(text) == 2:
        year += 2000 if year < TWO_DIGIT_YEAR_PIVOT else 1900
    return year


def _make_date(year: int, month: int, day: int) -> date | None:
    if not MIN_YEAR <= year <= MAX_YEAR:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _numeric_order(first: int, second: int, separator: str) -> DateOrder | None:
    """The order this date proves on its own, if any."""
    if first > 12 >= second:
        return "DMY"
    if second > 12 >= first:
        return "MDY"
    if separator == ".":  # dotted dates are day-first (European convention)
        return "DMY"
    return None


def infer_date_order(raws: Iterable[str | None]) -> DateOrder | None:
    """Day-first or month-first, if the document's numeric dates agree on one."""
    seen: set[DateOrder] = set()
    for raw in raws:
        if raw and (match := _NUMERIC.fullmatch(_date_text(raw))):
            order = _numeric_order(int(match[1]), int(match[3]), match[2])
            if order is not None:
                seen.add(order)
    return seen.pop() if len(seen) == 1 else None


def parse_date(
    raw: str | None, *, order: DateOrder | None = None, default_order: DateOrder = "DMY"
) -> Parsed[date]:
    """`order`: what the document itself shows (see `infer_date_order`). Without it, an
    ambiguous numeric date is read in `default_order` and flagged AMBIGUOUS_DATE."""
    if raw is None or not raw.strip():
        return Parsed(None)
    if _has_foreign_digits(_clean(raw)):
        return _INVALID_DATE  # English only: ASCII digits
    text = _date_text(raw)

    if match := _ISO.fullmatch(text):
        value = _make_date(int(match[1]), int(match[2]), int(match[3]))
        return Parsed(value) if value else _INVALID_DATE

    if match := _NUMERIC.fullmatch(text):
        first, separator, second, year = int(match[1]), match[2], int(match[3]), _year(match[4])
        proven = _numeric_order(first, second, separator)
        chosen = proven or order or default_order
        day, month = (first, second) if chosen == "DMY" else (second, first)
        value = _make_date(year, month, day)
        if value is None:
            return _INVALID_DATE
        if proven or order or first == second:
            return Parsed(value)
        other = _make_date(year, day, month)
        return Parsed(
            value,
            Issue(
                RuleCode.AMBIGUOUS_DATE,
                f"Day and month order is unclear; read as {'day' if chosen == 'DMY' else 'month'}"
                " first",
                candidates=tuple(d.isoformat() for d in (value, other) if d is not None),
            ),
        )

    for pattern, layout in (
        (_DAY_MONTH_YEAR, "dmy"),
        (_MONTH_DAY_YEAR, "mdy"),
        (_YEAR_MONTH_DAY, "ymd"),
    ):
        if match := pattern.fullmatch(text):
            parts = dict(zip(layout, match.groups(), strict=True))
            month_number = _MONTHS.get(parts["m"])
            if month_number is None:
                return _INVALID_DATE
            value = _make_date(_year(parts["y"]), month_number, int(parts["d"]))
            return Parsed(value) if value else _INVALID_DATE

    return _INVALID_DATE  # includes "March 2024": no day printed, so none is made up


# --- identifiers -------------------------------------------------------------------------

_LEGAL_SUFFIXES: Final = frozenset(
    """
    ltd limited llc llp inc incorporated corp corporation co plc pvt private pte
    pty gmbh ag kg sa sas sarl srl spa bv nv oy ab as aps
    """.split()  # noqa: SIM905 (word list)
)


def normalize_invoice_number(raw: str | None) -> str | None:
    """Key for duplicate detection: upper case, letters and digits only.
    "inv-2024/0042" and "INV 2024 0042" both → "INV20240042"."""
    if raw is None:
        return None
    key = "".join(ch for ch in _clean(raw).upper() if ch.isalnum())
    return key or None


def normalize_supplier(raw: str | None) -> str | None:
    """Key for duplicate detection and fuzzy matching: lower case, no punctuation, no
    trailing legal form. "ACME Supplies (Pvt.) Ltd." → "acme supplies"."""
    if raw is None:
        return None
    text = _clean(raw).casefold().replace("&", " and ")
    words = re.sub(r"[^\w\s]", " ", text).split()
    core = list(words)
    while core and (core[-1] in _LEGAL_SUFFIXES or core[-1] == "and"):  # "Acme & Co. Ltd"
        core.pop()
    return " ".join(core or words) or None


# --- whole invoice -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class NormalizedLineItem:
    description: str | None
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None


@dataclass(frozen=True, slots=True)
class NormalizedInvoice:
    invoice_number: str | None
    invoice_number_norm: str | None
    invoice_date: date | None
    supplier_name: str | None
    supplier_norm: str | None
    customer_name: str | None
    subtotal: Decimal | None
    tax: Decimal | None
    discount: Decimal | None
    shipping: Decimal | None
    total: Decimal | None
    currency: str | None
    line_items: tuple[NormalizedLineItem, ...]
    issues: tuple[FieldIssue, ...]
    decimal_separator: Separator | None  # what the document showed, for the reviewer
    date_order: DateOrder | None


_MONEY_FIELDS: Final = ("subtotal", "tax", "discount", "shipping", "total")


def normalize_invoice(
    fields: InvoiceFields,
    *,
    default_date_order: DateOrder = "DMY",
    decimal_separator: Separator | None = None,
    currency_defaults: Mapping[str, str] | None = None,
) -> NormalizedInvoice:
    """`decimal_separator`: when the source settles it (Excel numeric cells are always
    written with "."); otherwise it is inferred from the invoice's own numbers."""
    issues: list[FieldIssue] = []

    def keep[T](path: str, parsed: Parsed[T]) -> T | None:
        if parsed.issue is not None:
            issue = parsed.issue
            issues.append(FieldIssue(path, issue.code, issue.message, issue.candidates))
        return parsed.value

    header = fields.header()
    money_raws = [header[name].value for name in _MONEY_FIELDS]
    item_raws = [
        raw for item in fields.line_items for raw in (item.quantity, item.unit_price, item.amount)
    ]
    separator = decimal_separator or infer_decimal_separator([*money_raws, *item_raws])
    date_order = infer_date_order([header["invoice_date"].value])

    money = {
        name: keep(name, parse_amount(header[name].value, decimal_hint=separator))
        for name in _MONEY_FIELDS
    }
    line_items = tuple(
        NormalizedLineItem(
            description=item.description,
            quantity=keep(
                f"line_items[{i}].quantity", parse_quantity(item.quantity, decimal_hint=separator)
            ),
            unit_price=keep(
                f"line_items[{i}].unit_price",
                parse_amount(item.unit_price, decimal_hint=separator),
            ),
            amount=keep(
                f"line_items[{i}].amount", parse_amount(item.amount, decimal_hint=separator)
            ),
        )
        for i, item in enumerate(fields.line_items)
    )
    marks = [
        mark
        for raw in [
            *money_raws,
            *(item.unit_price for item in fields.line_items),
            *(item.amount for item in fields.line_items),
        ]
        for mark in currency_marks(raw)
    ]
    invoice_number = header["invoice_number"].value
    supplier = header["supplier_name"].value
    return NormalizedInvoice(
        invoice_number=invoice_number,
        invoice_number_norm=normalize_invoice_number(invoice_number),
        invoice_date=keep(
            "invoice_date",
            parse_date(
                header["invoice_date"].value, order=date_order, default_order=default_date_order
            ),
        ),
        supplier_name=supplier,
        supplier_norm=normalize_supplier(supplier),
        customer_name=header["customer_name"].value,
        subtotal=money["subtotal"],
        tax=money["tax"],
        discount=money["discount"],
        shipping=money["shipping"],
        total=money["total"],
        currency=keep(
            "currency",
            normalize_currency(header["currency"].value, marks, defaults=currency_defaults),
        ),
        line_items=line_items,
        issues=tuple(issues),
        decimal_separator=separator,
        date_order=date_order,
    )
