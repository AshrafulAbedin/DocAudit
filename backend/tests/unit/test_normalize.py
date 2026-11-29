"""Normalizers: printed text → Decimal / date / ISO code, strictly. Table-driven: each row is
a printed value and what it must (or must not) become."""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.pipeline.extract.normalize import (
    ISO_4217,
    currency_marks,
    infer_date_order,
    infer_decimal_separator,
    lookup_currency,
    normalize_currency,
    normalize_invoice,
    normalize_invoice_number,
    normalize_supplier,
    parse_amount,
    parse_currency_defaults,
    parse_date,
    parse_quantity,
)
from app.pipeline.extract.schema import InvoiceFields
from app.pipeline.validate.codes import RuleCode

MINUS = chr(0x2212)
NBSP = chr(0x00A0)
NARROW_NBSP = chr(0x202F)
RIGHT_QUOTE = chr(0x2019)

# --- amounts -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1240.00", "1240.00"),
        ("1,234.56", "1234.56"),
        ("1.234,56", "1234.56"),
        ("1 234,56", "1234.56"),
        (f"1{NBSP}234,56", "1234.56"),
        (f"1{NARROW_NBSP}234,56", "1234.56"),
        ("1'234.56", "1234.56"),
        (f"1{RIGHT_QUOTE}234.56", "1234.56"),
        ("1,234,567.89", "1234567.89"),
        ("1.234.567,89", "1234567.89"),
        ("1.234.567", "1234567"),
        ("1,23,456.78", "123456.78"),  # Indian grouping
        ("12,34,56,789.00", "123456789.00"),
        ("1234,567", "1234.567"),  # can't be thousands (no group of 1-3 before)
        ("0.500", "0.500"),  # a leading zero group is never thousands
        ("150,5", "150.5"),
        (".50", "0.50"),
        ("0", "0"),
        ("1,240.00", "1240.00"),
        ("".join(chr(0xFF10 + int(d)) for d in "123") + "." + chr(0xFF14) + chr(0xFF15), "123.45"),
    ],
)
def test_amount_formats(raw: str, expected: str) -> None:
    parsed = parse_amount(raw)
    assert parsed == parse_amount(raw)  # deterministic
    assert parsed.issue is None
    assert parsed.value == Decimal(expected)
    assert str(parsed.value) == expected  # exact digits kept, no float on the way


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("(150.00)", "-150.00"),
        ("-150.00", "-150.00"),
        (f"{MINUS}150.00", "-150.00"),
        ("150.00-", "-150.00"),
        ("150.00 CR", "-150.00"),
        ("150.00CR", "-150.00"),
        ("150.00 Cr.", "-150.00"),
        ("150.00 DR", "150.00"),
        ("-$150", "-150"),
        ("$-150", "-150"),
        ("USD -1,240.00", "-1240.00"),
        ("+150.00", "150.00"),
    ],
)
def test_amount_signs(raw: str, expected: str) -> None:
    parsed = parse_amount(raw)
    assert parsed.issue is None
    assert parsed.value == Decimal(expected)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("$1,240.00", "1240.00"),
        ("USD 1,240.00", "1240.00"),
        ("1.240,00 €", "1240.00"),
        ("€1.240,00", "1240.00"),
        ("Tk. 5,000.00", "5000.00"),
        ("৳ 5,000.50", "5000.50"),
        ("US$ 99.99", "99.99"),
        ("100 SCR", "100"),  # Seychelles rupee, not a credit marker
        ("Rs.500", "500"),  # the dot after Rs is not a decimal point
        ("1,240.00 USD", "1240.00"),
        (chr(0xFF04) + "1,240.00", "1240.00"),  # full-width dollar sign
    ],
)
def test_amount_with_currency(raw: str, expected: str) -> None:
    parsed = parse_amount(raw)
    assert parsed.issue is None
    assert parsed.value == Decimal(expected)


@pytest.mark.parametrize(
    "raw",
    [
        "1,240.0O",  # OCR: letter O. Never "fixed" to 1240.00
        "l,240.00",  # OCR: letter l
        "1,24,0.00",
        "1.234 567,00",  # mixed grouping
        "1,234.567.89",
        "100.",
        "1,000,",
        "10 x 5",
        "1,240.00 1,250.00",
        "approx 500",
        "Total 500",
        "(-150.00)",  # two negative markers: contradictory
        "-150.00 CR",
        "--150",
        "N/A",
        "-",
        "—",
        "1e5",
        "100,000,000,000,000.00",  # beyond NUMERIC(18,4)
    ],
)
def test_unreadable_amounts_are_invalid_not_guessed(raw: str) -> None:
    parsed = parse_amount(raw)
    assert parsed.value is None
    assert parsed.issue is not None and parsed.issue.code == RuleCode.INVALID_NUMBER


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_absent_amount_is_none_without_issue(raw: str | None) -> None:
    assert parse_amount(raw).value is None
    assert parse_amount(raw).issue is None


@pytest.mark.parametrize(
    ("raw", "hint", "expected", "ambiguous"),
    [
        ("1,234", None, "1234", True),
        ("1.234", None, "1234", True),
        ("1,234", ".", "1234", False),  # the document uses "." for decimals
        ("1,234", ",", "1.234", False),  # the document uses "," for decimals
        ("1.234", ",", "1234", False),
        ("1.234", ".", "1.234", False),
        ("1,234.00", ",", "1234.00", False),  # its own structure wins over the hint
    ],
)
def test_three_digits_after_one_separator(
    raw: str, hint: Any, expected: str, ambiguous: bool
) -> None:
    parsed = parse_amount(raw, decimal_hint=hint)
    assert parsed.value == Decimal(expected)
    if ambiguous:
        assert parsed.issue is not None
        assert parsed.issue.code == RuleCode.AMBIGUOUS_NUMBER
        assert set(parsed.issue.candidates) == {"1234", "1.234"}
    else:
        assert parsed.issue is None


@pytest.mark.parametrize(
    ("raws", "expected"),
    [
        (["1,234.56", "10"], "."),
        (["1.234,56", "150,00"], ","),
        (["1,234", "99.95"], "."),
        (["1.234.567"], ","),  # repeated "." groups, so "," is the decimal one
        (["1,234", "1.234"], None),  # nothing proves either
        (["10.50", "10,50"], None),  # the document contradicts itself
        ([None, "", "N/A"], None),
    ],
)
def test_decimal_separator_from_the_document(raws: list[str | None], expected: str | None) -> None:
    assert infer_decimal_separator(raws) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("10", "10"),
        ("2.5", "2.5"),
        ("2,5", "2.5"),
        ("1,000", "1000"),
        ("10 pcs", "10"),
        ("3 hrs", "3"),
        ("12 Stk.", "12"),
        ("-2", "-2"),  # returns are flagged by the rules, not here
    ],
)
def test_quantities(raw: str, expected: str) -> None:
    parsed = parse_quantity(raw, decimal_hint=".")
    assert parsed.issue is None
    assert parsed.value == Decimal(expected)


@pytest.mark.parametrize("raw", ["pcs 10", "10 x 5", "about 10", "10 boxes of 12", "ten"])
def test_unreadable_quantities(raw: str) -> None:
    parsed = parse_quantity(raw)
    assert parsed.value is None
    assert parsed.issue is not None and parsed.issue.code == RuleCode.INVALID_NUMBER


def test_currency_marks_are_reported() -> None:
    assert currency_marks("USD 1,240.00") == ("USD",)
    assert currency_marks("1.240,00 €") == ("€",)
    assert currency_marks("1,240.00") == ()
    assert currency_marks(None) == ()


# --- currency ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("USD", "USD"),
        ("usd", "USD"),
        (" EUR ", "EUR"),
        ("€", "EUR"),
        ("Euro", "EUR"),
        ("£", "GBP"),
        ("US$", "USD"),
        ("A$", "AUD"),
        ("C$", "CAD"),
        ("HK$", "HKD"),
        ("R$", "BRL"),
        ("৳", "BDT"),
        ("Tk", "BDT"),
        ("Tk.", "BDT"),
        ("TK", "BDT"),
        ("Taka", "BDT"),
        ("₹", "INR"),
        ("zł", "PLN"),
        ("Kč", "CZK"),
        ("CHF", "CHF"),
        ("Fr.", "CHF"),
        ("RM", "MYR"),
        ("₺", "TRY"),
        ("BGN", "BGN"),  # withdrawn 2026 but on invoices under audit
    ],
)
def test_currency_codes_and_symbols(raw: str, expected: str) -> None:
    parsed = normalize_currency(raw)
    assert parsed.issue is None
    assert parsed.value == expected
    assert parsed.value in ISO_4217


@pytest.mark.parametrize(
    ("raw", "candidates"),
    [
        ("$", {"USD", "CAD", "AUD"}),
        ("¥", {"JPY", "CNY"}),
        ("Rs.", {"INR", "PKR"}),
        (chr(0x20A8), {"INR", "PKR"}),  # rupee sign
        ("kr", {"SEK", "NOK", "DKK"}),
        ("Dhs", {"AED", "MAD"}),
    ],
)
def test_shared_symbols_are_not_resolved_by_guessing(raw: str, candidates: set[str]) -> None:
    parsed = normalize_currency(raw)
    assert parsed.value is None
    assert parsed.issue is not None and parsed.issue.code == RuleCode.UNKNOWN_CURRENCY
    assert candidates <= set(parsed.issue.candidates)


@pytest.mark.parametrize("raw", ["XYZ", "Dollarz", "XAU", "XXX", "123", "EURO DOLLAR"])
def test_unknown_currency(raw: str) -> None:
    parsed = normalize_currency(raw)
    assert parsed.value is None
    assert parsed.issue is not None and parsed.issue.code == RuleCode.UNKNOWN_CURRENCY


@pytest.mark.parametrize(
    ("raw", "marks", "expected"),
    [
        ("$", ["USD"], "USD"),  # "USD 1,240.00" printed on the invoice settles "$"
        ("$", ["$", "CAD"], "CAD"),
        ("Rs", ["₹"], "INR"),
        ("USD", ["$"], "USD"),
        ("USD", ["USD", "US$"], "USD"),
    ],
)
def test_amount_marks_settle_the_currency(raw: str, marks: list[str], expected: str) -> None:
    assert normalize_currency(raw, marks).value == expected


@pytest.mark.parametrize(("raw", "marks"), [("USD", ["€"]), ("€", ["£"]), ("$", ["€"])])
def test_conflicting_currency_is_flagged(raw: str, marks: list[str]) -> None:
    parsed = normalize_currency(raw, marks)
    assert parsed.value is None
    assert parsed.issue is not None and parsed.issue.code == RuleCode.UNKNOWN_CURRENCY
    assert "different currency" in parsed.issue.message


def test_every_mapped_symbol_points_at_iso_codes() -> None:
    for raw in ["$", "€", "£", "¥", "৳", "Rs", "kr", "Dhs", "E£", "NT$", "QR"]:
        candidates = lookup_currency(raw)
        assert candidates, raw
        assert set(candidates) <= ISO_4217, raw


# --- dates -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("14/03/2024", date(2024, 3, 14)),  # day > 12: day first, proven
        ("03/14/2024", date(2024, 3, 14)),  # second > 12: month first, proven
        ("14-03-2024", date(2024, 3, 14)),
        ("14.03.2024", date(2024, 3, 14)),
        ("03.04.2024", date(2024, 4, 3)),  # dotted dates are day first
        ("14/03/24", date(2024, 3, 14)),
        ("14/03/85", date(1985, 3, 14)),
        ("05/05/2024", date(2024, 5, 5)),  # day == month: no ambiguity
        ("2024-03-14", date(2024, 3, 14)),
        ("2024/3/4", date(2024, 3, 4)),
        ("2024.03.14", date(2024, 3, 14)),
        ("2024-03-14T10:30:00Z", date(2024, 3, 14)),
        ("2024-03-14 10:30:00+06:00", date(2024, 3, 14)),
        ("14/03/2024 10:30 am", date(2024, 3, 14)),
        ("14 March 2024", date(2024, 3, 14)),
        ("14 Mar 2024", date(2024, 3, 14)),
        ("14-Mar-24", date(2024, 3, 14)),
        ("14-MAR-2024", date(2024, 3, 14)),
        ("14th March, 2024", date(2024, 3, 14)),
        ("14th of March 2024", date(2024, 3, 14)),
        ("Thursday, 14 March 2024", date(2024, 3, 14)),
        ("Thu, 14 Mar 2024", date(2024, 3, 14)),
        ("March 14, 2024", date(2024, 3, 14)),
        ("Mar. 14, 2024", date(2024, 3, 14)),
        ("Sept 3, 2024", date(2024, 9, 3)),
        ("May 1st 2024", date(2024, 5, 1)),
        ("2024-Mar-14", date(2024, 3, 14)),
        ("29/02/2024", date(2024, 2, 29)),  # leap day
    ],
)
def test_date_formats(raw: str, expected: date) -> None:
    parsed = parse_date(raw)
    assert parsed.issue is None
    assert parsed.value == expected


@pytest.mark.parametrize(
    ("raw", "order", "default", "expected", "ambiguous"),
    [
        ("03/04/2024", None, "DMY", date(2024, 4, 3), True),
        ("03/04/2024", None, "MDY", date(2024, 3, 4), True),
        ("03/04/2024", "DMY", "MDY", date(2024, 4, 3), False),  # the document showed DMY
        ("03/04/2024", "MDY", "DMY", date(2024, 3, 4), False),
        ("14/03/2024", "MDY", "MDY", date(2024, 3, 14), False),  # proven beats a hint
    ],
)
def test_day_month_ambiguity(
    raw: str, order: Any, default: Any, expected: date, ambiguous: bool
) -> None:
    parsed = parse_date(raw, order=order, default_order=default)
    assert parsed.value == expected
    if ambiguous:
        assert parsed.issue is not None and parsed.issue.code == RuleCode.AMBIGUOUS_DATE
        assert set(parsed.issue.candidates) == {"2024-04-03", "2024-03-04"}
    else:
        assert parsed.issue is None


@pytest.mark.parametrize(
    "raw",
    [
        "March 2024",  # no day printed: none is made up
        "14 March",  # no year printed
        "2024",
        "31/02/2024",
        "30/02/2024",
        "29/02/2023",  # not a leap year
        "13/13/2024",
        "32/01/2024",
        "14/03-2024",  # mixed separators
        "14 Marchember 2024",
        "14/03/1850",  # outside 1900-2100
        "yesterday",
        "today",
        "next Friday",
        "14 März 2024",  # English month names only (for now)
        "20240314",
        "10:30",
    ],
)
def test_unreadable_dates_are_invalid(raw: str) -> None:
    parsed = parse_date(raw)
    assert parsed.value is None
    assert parsed.issue is not None and parsed.issue.code == RuleCode.INVALID_DATE


@pytest.mark.parametrize("raw", [None, "", "  "])
def test_absent_date(raw: str | None) -> None:
    assert parse_date(raw) == parse_date(None)
    assert parse_date(raw).value is None and parse_date(raw).issue is None


@pytest.mark.parametrize(
    ("raws", "expected"),
    [
        (["14/03/2024"], "DMY"),
        (["03/14/2024"], "MDY"),
        (["03.04.2024"], "DMY"),
        (["03/04/2024"], None),
        (["14/03/2024", "03/04/2024"], "DMY"),
        (["14/03/2024", "03/14/2024"], None),  # contradicts itself
        (["14 March 2024", None], None),
    ],
)
def test_date_order_from_the_document(raws: list[str | None], expected: str | None) -> None:
    assert infer_date_order(raws) == expected


# --- identifiers -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("INV-2024-0042", "INV20240042"),
        ("inv 2024 0042", "INV20240042"),
        ("INV/2024/0042", "INV20240042"),
        ("#0042", "0042"),  # leading zeros kept: 42 and 0042 may be different invoices
        ("No. 42", "NO42"),
        ("---", None),
        (None, None),
    ],
)
def test_invoice_number_key(raw: str | None, expected: str | None) -> None:
    assert normalize_invoice_number(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ACME Supplies Ltd", "acme supplies"),
        ("ACME Supplies Ltd.", "acme supplies"),
        ("Acme Supplies (Pvt.) Limited", "acme supplies"),
        ("ACME SUPPLIES LLC", "acme supplies"),
        ("Northwind Office Supply GmbH", "northwind office supply"),
        ("Acme & Co. Ltd", "acme"),
        ("Smith & Sons", "smith and sons"),
        ("The Company", "the company"),  # "company" is a word, not a legal form
        ("Ltd", "ltd"),  # nothing but a legal form: keep it rather than return nothing
        ("  Acme   Supplies  ", "acme supplies"),
        (None, None),
    ],
)
def test_supplier_key(raw: str | None, expected: str | None) -> None:
    assert normalize_supplier(raw) == expected


# --- whole invoice -----------------------------------------------------------------------


def _field(value: str | None) -> dict[str, Any]:
    if value is None:
        return {"value": None, "confidence": 0.0, "evidence": None}
    return {"value": value, "confidence": 0.9, "evidence": {"page": 1, "quote": value}}


def invoice(**values: str | None) -> InvoiceFields:
    header = {
        "invoice_number": "INV-2024-0042",
        "invoice_date": "03/04/2024",
        "supplier_name": "ACME Supplies Ltd",
        "customer_name": None,
        "subtotal": "1.000,00",
        "tax": "150,00",
        "discount": None,
        "shipping": None,
        "total": "1.150,00",
        "currency": "€",
    }
    items = values.pop("items", None)
    header.update(values)
    data: dict[str, Any] = {name: _field(value) for name, value in header.items()}
    data["line_items"] = (
        items
        if items is not None
        else [
            {
                "description": "A4 Paper",
                "quantity": "1.000",
                "unit_price": "1,00",
                "amount": "1.000,00",
                "confidence": 0.9,
                "evidence": None,
            }
        ]
    )
    data["warnings"] = []
    return InvoiceFields.model_validate(data)


def test_invoice_uses_the_documents_own_conventions() -> None:
    result = normalize_invoice(invoice())

    assert result.decimal_separator == ","
    assert result.subtotal == Decimal("1000.00")
    assert result.tax == Decimal("150.00")
    assert result.total == Decimal("1150.00")
    assert result.line_items[0].quantity == Decimal("1000")  # "1.000" in a comma-decimal doc
    assert result.line_items[0].unit_price == Decimal("1.00")
    assert result.currency == "EUR"
    assert result.invoice_number_norm == "INV20240042"
    assert result.supplier_norm == "acme supplies"
    assert result.discount is None and result.shipping is None


def test_invoice_reports_issues_with_field_paths() -> None:
    items = [
        {
            "description": "Toner",
            "quantity": "2",
            "unit_price": "89.0O",
            "amount": "178.00",
            "confidence": 0.8,
            "evidence": None,
        }
    ]
    result = normalize_invoice(invoice(total="1,150.00", subtotal=None, tax=None, items=items))

    by_field = {issue.field: issue for issue in result.issues}
    assert by_field["invoice_date"].code == RuleCode.AMBIGUOUS_DATE
    assert by_field["line_items[0].unit_price"].code == RuleCode.INVALID_NUMBER
    assert result.invoice_date == date(2024, 4, 3)  # default day-first, flagged
    assert result.line_items[0].unit_price is None
    assert result.line_items[0].amount == Decimal("178.00")


def test_invoice_default_date_order_is_configurable() -> None:
    result = normalize_invoice(invoice(), default_date_order="MDY")
    assert result.invoice_date == date(2024, 3, 4)


def test_ambiguous_dollar_settled_by_an_amount_mark() -> None:
    result = normalize_invoice(invoice(currency="$", total="USD 1,150.00", subtotal="1,000.00"))
    assert result.currency == "USD"
    assert not [i for i in result.issues if i.field == "currency"]


def test_currency_conflict_with_amounts() -> None:
    result = normalize_invoice(invoice(currency="USD", total="1.150,00 €"))
    assert result.currency is None
    assert [i.code for i in result.issues if i.field == "currency"] == [RuleCode.UNKNOWN_CURRENCY]


def test_missing_values_stay_missing() -> None:
    """Nothing is filled in: no currency from the amounts' marks, no total from the parts,
    no date from today."""
    result = normalize_invoice(
        invoice(currency=None, total=None, invoice_date=None, subtotal="USD 1,000.00", items=[])
    )
    assert result.currency is None
    assert result.total is None
    assert result.invoice_date is None
    assert result.issues == ()  # absent is not an error here; the rules report it


def test_money_is_decimal_everywhere() -> None:
    result = normalize_invoice(invoice())
    for value in (result.subtotal, result.tax, result.total, result.line_items[0].amount):
        assert isinstance(value, Decimal)


# --- Bangladeshi taka, English only --------------------------------------------------------

TAKA_SIGN = chr(0x09F3)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Tk. 1,00,000/-", "100000"),
        ("Tk 5,00,000.00", "500000.00"),
        (f"{TAKA_SIGN} 1,25,000.50", "125000.50"),
        (f"{TAKA_SIGN}12,34,567.00", "1234567.00"),
        ("BDT 2,50,000.00", "250000.00"),
        ("Tk.5000/=", "5000"),
        ("5,000.00=/=", "5000.00"),
        ("1,50,000/- Taka", "150000"),
        ("Tk. 12,500.00 only", "12500.00"),
        ("Taka 12,500.00 Only.", "12500.00"),
        ("(Tk. 1,500.00)", "-1500.00"),
        ("1,00,00,000.00", "10000000.00"),  # one crore
        ("Tk.5,000.00", "5000.00"),  # the dot after Tk is not a decimal point
    ],
)
def test_taka_amounts(raw: str, expected: str) -> None:
    parsed = parse_amount(raw)
    assert parsed.issue is None
    assert parsed.value == Decimal(expected)
    for mark in currency_marks(raw):
        assert normalize_currency(mark).value == "BDT"


@pytest.mark.parametrize("raw", ["Tk", "Tk.", "TK", "Taka", "BDT", TAKA_SIGN])
def test_taka_currency(raw: str) -> None:
    assert normalize_currency(raw).value == "BDT"


def test_taka_invoice_end_to_end() -> None:
    result = normalize_invoice(
        invoice(
            currency="Tk.",
            subtotal="1,00,000.00",
            tax="15,000.00",
            total="Tk. 1,15,000/-",
            invoice_date="14/03/2024",
            items=[],
        )
    )
    assert result.currency == "BDT"
    assert result.decimal_separator == "."
    assert (result.subtotal, result.tax, result.total) == (
        Decimal("100000.00"),
        Decimal("15000.00"),
        Decimal("115000"),
    )
    assert result.issues == ()


def _bengali(digits: str) -> str:
    return "".join(chr(0x09E6 + int(d)) if d.isdigit() else d for d in digits)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (_bengali("1,00,000.00"), Decimal("100000.00")),
        (f"{TAKA_SIGN} {_bengali('500')}", Decimal(500)),
        (f"{_bengali('12,500.00')}/-", Decimal(12500)),
    ],
)
def test_bengali_digits_are_read(raw: str, expected: Decimal) -> None:
    parsed = parse_amount(raw)
    assert parsed.issue is None
    assert parsed.value == expected


def test_bengali_digit_dates_are_read() -> None:
    assert parse_date(_bengali("2024-03-14")).value == date(2024, 3, 14)
    assert parse_date(_bengali("26/10/25")).value == date(2025, 10, 26)


def test_bengali_invoice_numbers_match_their_ascii_form() -> None:
    # A challan numbered "১০১৭৩৩" and an export listing "101733" are the same document.
    assert normalize_invoice_number(_bengali("101733")) == "101733"


# --- configured defaults for shared symbols (CURRENCY_DEFAULTS) ------------------------------

DEFAULTS = {"$": "USD", "RS": "INR"}


@pytest.mark.parametrize(
    ("raw", "marks", "expected", "flagged"),
    [
        ("$", [], "USD", True),  # nothing printed settles it: the default, flagged
        ("US$", [], "USD", False),  # not shared: no default needed
        ("$", ["CAD"], "CAD", False),  # printed text beats the default
        ("A$", [], "AUD", False),
        ("Rs", [], "INR", True),
        ("Rs.", [], "INR", True),
    ],
)
def test_shared_symbol_uses_the_configured_default(
    raw: str, marks: list[str], expected: str, flagged: bool
) -> None:
    parsed = normalize_currency(raw, marks, defaults=DEFAULTS)

    assert parsed.value == expected
    if flagged:
        assert parsed.issue is not None and parsed.issue.code == RuleCode.AMBIGUOUS_CURRENCY
        assert parsed.issue.candidates[0] == expected  # the reading first, then alternatives
        assert len(parsed.issue.candidates) > 1
    else:
        assert parsed.issue is None


def test_a_symbol_without_a_default_stays_unresolved() -> None:
    parsed = normalize_currency("kr", defaults=DEFAULTS)

    assert parsed.value is None
    assert parsed.issue is not None and parsed.issue.code == RuleCode.UNKNOWN_CURRENCY


def test_the_default_never_overrides_a_conflict() -> None:
    parsed = normalize_currency("$", ["€"], defaults=DEFAULTS)

    assert parsed.value is None
    assert parsed.issue is not None and parsed.issue.code == RuleCode.UNKNOWN_CURRENCY


@pytest.mark.parametrize("raw", ["৳", "Tk", "Tk.", "TK", "Taka", "taka", "BDT", "টাকা"])
def test_taka_in_every_spelling(raw: str) -> None:
    assert normalize_currency(raw).value == "BDT"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1,000 টাকা", Decimal(1000)),
        ("৳ 1,00,000/-", Decimal(100000)),
        ("Tk. 500 only", Decimal(500)),
    ],
)
def test_taka_amounts_with_the_bangla_word(raw: str, expected: Decimal) -> None:
    assert parse_amount(raw).value == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("$=USD", {"$": "USD"}),
        (" $ = usd , ¥=JPY, Rs=INR ", {"$": "USD", "¥": "JPY", "RS": "INR"}),
        ("", {}),
    ],
)
def test_parse_currency_defaults(text: str, expected: dict[str, str]) -> None:
    assert parse_currency_defaults(text) == expected


@pytest.mark.parametrize("text", ["$=EUR", "@=USD", "$USD", "=USD"])
def test_bad_currency_defaults_are_rejected(text: str) -> None:
    with pytest.raises(ValueError):
        parse_currency_defaults(text)
