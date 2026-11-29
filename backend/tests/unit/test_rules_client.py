"""The free rules extractor (LLM_PROVIDER=rules): which labels it reads, what it refuses,
and that every value it returns is proven by the evidence check like a model's answer."""

from dataclasses import dataclass

import pytest

from app.core.config import Settings
from app.pipeline.extract.columns import LLMHeaderMapper
from app.pipeline.extract.evidence import verify_evidence
from app.pipeline.extract.invoice import build_request, extract_invoice
from app.pipeline.extract.llm_client import (
    ClaudeClient,
    LLMRequest,
    LLMRequestError,
    LLMUsage,
    get_llm_client,
)
from app.pipeline.extract.normalize import normalize_invoice
from app.pipeline.extract.rules_client import (
    CONF_SUPPLIER_GUESS,
    RULES_MODEL,
    RulesClient,
)
from app.pipeline.extract.schema import InvoiceFields
from app.pipeline.extract.segment import LLMPageClassifier


@dataclass(frozen=True)
class P:
    page_no: int
    text: str


def extract(*texts: str) -> InvoiceFields:
    """Extract, then run the evidence check: every value must survive it untouched."""
    pages = [P(number, text) for number, text in enumerate(texts, start=1)]
    fields = extract_invoice(RulesClient(), pages).fields
    verified = verify_evidence(fields, pages)
    assert verified.issues == (), "the rules returned a value the page doesn't prove"
    assert verified.fields == fields
    return fields


def value(fields: InvoiceFields, name: str) -> str | None:
    return fields.header()[name].value


# --- header fields: one label, one value -----------------------------------------------------


@pytest.mark.parametrize(
    ("text", "name", "expected"),
    [
        # invoice number
        ("Invoice No: INV-2026-0042", "invoice_number", "INV-2026-0042"),
        ("Invoice Number: 2026/118", "invoice_number", "2026/118"),
        ("Invoice #: 123-A", "invoice_number", "123-A"),
        ("Bill No. 10234", "invoice_number", "10234"),
        ("Credit Note No: CN-7", "invoice_number", "CN-7"),
        ("INVOICE INV-77", "invoice_number", "INV-77"),  # generic label, still a number
        ("চালান নং: 7781", "invoice_number", "7781"),
        ("Invoice Date: 14/03/2026", "invoice_number", None),  # a date is not a number
        ("Order No: PO-5521", "invoice_number", None),  # someone else's number
        # date
        ("Invoice Date: 14/03/2026", "invoice_date", "14/03/2026"),
        ("Date: March 4, 2026", "invoice_date", "March 4, 2026"),
        ("Issued: 4 Mar 2026", "invoice_date", "4 Mar 2026"),
        ("Dated 2026-01-05", "invoice_date", "2026-01-05"),
        ("তারিখ: 01/02/2026", "invoice_date", "01/02/2026"),
        ("Due Date: 2026-02-05", "invoice_date", None),
        ("Delivery date: 2026-02-05", "invoice_date", None),
        # customer
        ("Bill To: Globex Corp", "customer_name", "Globex Corp"),
        ("Customer: Initech", "customer_name", "Initech"),
        ("Customer copy", "customer_name", None),  # a weak label needs its colon
        ("Ship To: Warehouse 4", "customer_name", None),
        # amounts
        ("Subtotal: 1,000.00", "subtotal", "1,000.00"),
        ("Sub Total 1,000.00", "subtotal", "1,000.00"),
        ("Sub-total: 1.000,00", "subtotal", "1.000,00"),
        ("Total excl. VAT: 200.00", "subtotal", "200.00"),
        ("VAT 15%: 150.00", "tax", "150.00"),
        ("Tax (7.5%) 75.00", "tax", "75.00"),
        ("Total VAT: 150.00", "tax", "150.00"),
        ("VAT: 15%", "tax", None),  # a rate is not an amount
        ("VAT Reg No: 123456789", "tax", None),
        ("Discount: -50.00", "discount", "-50.00"),  # the sign as printed
        ("Shipping & Handling: 25.00", "shipping", "25.00"),
        ("Delivery charge 15.00", "shipping", "15.00"),
        ("Delivery Date: 2026-01-01", "shipping", None),
        ("Total Due: 1,150.00 USD", "total", "1,150.00 USD"),
        ("Grand Total: $ 334.25", "total", "$ 334.25"),
        ("Total ........ 99.00", "total", "99.00"),
        ("TOTAL = EUR 1.150,00", "total", "EUR 1.150,00"),
        ("Total: 1 150,00 EUR", "total", "1 150,00 EUR"),  # space-grouped thousands
        ("Total (incl. VAT): 115.00", "total", "115.00"),
        ("Total: (1,150.00)", "total", "(1,150.00)"),  # credit note in brackets
        ("মোট: ৳ 1,00,000/-", "total", "৳ 1,00,000/-"),
        ("Total Qty: 12", "total", None),
        ("Total: 2 300.00", "total", None),  # two numbers: never joined into 2300.00
        ("Grand Total: 8 29,913.22", "total", None),  # OCR read "৳" as "8": not a total
        ("Thank you for your business.", "total", None),
    ],
)
def test_labelled_values(text: str, name: str, expected: str | None) -> None:
    assert value(extract(text), name) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Total Due: 1,150.00 USD", "USD"),
        ("Grand Total: $ 334.25", "$"),
        ("Total: Tk. 12,500.00 only", "Tk."),
        ("Currency: EUR\nTotal: 10.00", "EUR"),
        ("Total: 10.00", None),  # nothing printed: not assumed
    ],
)
def test_currency_comes_from_what_is_printed(text: str, expected: str | None) -> None:
    assert value(extract(text), "currency") == expected


def test_several_labels_on_one_line_each_get_their_own_value() -> None:
    fields = extract("Invoice No: 42   Date: 01/03/2026   Customer: Initech")

    assert value(fields, "invoice_number") == "42"
    assert value(fields, "invoice_date") == "01/03/2026"
    assert value(fields, "customer_name") == "Initech"


# --- layouts where the value is not next to its label ----------------------------------------


def test_value_on_the_line_under_its_label() -> None:
    fields = extract("Bill To:\nDhaka Textiles Ltd\nGrand Total\n$ 115.00")

    assert value(fields, "customer_name") == "Dhaka Textiles Ltd"
    assert value(fields, "total") == "$ 115.00"
    assert fields.total.evidence is not None
    assert fields.total.evidence.quote == "Grand Total\n$ 115.00"  # both lines are the proof


def test_row_of_labels_over_a_row_of_values_pairs_them_in_order() -> None:
    fields = extract("Sub Total  VAT  Grand Total\n26,500.00  3,975.00  30,475.00")

    assert (value(fields, "subtotal"), value(fields, "tax"), value(fields, "total")) == (
        "26,500.00",
        "3,975.00",
        "30,475.00",
    )


def test_rows_that_do_not_line_up_are_not_paired() -> None:
    fields = extract("Subtotal  VAT  Total\n100.00  115.00")  # 3 labels, 2 values

    assert (value(fields, "subtotal"), value(fields, "tax"), value(fields, "total")) == (
        None,
        None,
        None,
    )


def test_a_value_under_a_label_must_be_a_single_amount() -> None:
    assert value(extract("Total\n2 150.00 300.00"), "total") is None


# --- choosing between candidates -------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Total: 100.00\nGrand Total: 115.00", "115.00"),  # the specific label wins
        ("Total: 115.00\nAmount Paid: 115.00\nBalance Due: 0.00", "115.00"),
        ("Subtotal: 100.00\nTotal: 115.00", "115.00"),  # "Subtotal" holds no "total"
        ("Total: 50.00\nTotal: 115.00", "115.00"),  # same label: the last one is final
        ("Page total: 40.00\nTotal: 115.00", "115.00"),
    ],
)
def test_which_total_is_chosen(text: str, expected: str) -> None:
    assert value(extract(text), "total") == expected


def test_the_last_total_of_a_multi_page_invoice_is_kept() -> None:
    fields = extract("Invoice No: 7\nTotal: 50.00", "Total: 115.00")

    assert value(fields, "total") == "115.00"
    assert fields.total.evidence is not None and fields.total.evidence.page == 2


# --- supplier --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected", "confidence"),
    [
        ("ACME Supplies Ltd\nInvoice No: 1", "ACME Supplies Ltd", CONF_SUPPLIER_GUESS),
        ("INVOICE\nGlobex Trading\nInvoice No: 1", "Globex Trading", CONF_SUPPLIER_GUESS),
        ("Globex Trading - Bill\nBill No: 1", "Globex Trading", CONF_SUPPLIER_GUESS),
        ("Nice Ltd\nSupplier: Foo Ltd", "Foo Ltd", 0.85),  # a label beats the guess
        ("Invoice No: 1\nTotal: 5.00", None, 0.0),  # no name-like line at the top
        ("www.example.com\nTel: 555 0100\nInvoice No: 1", None, 0.0),
    ],
)
def test_supplier(text: str, expected: str | None, confidence: float) -> None:
    fields = extract(text)

    assert value(fields, "supplier_name") == expected
    assert fields.supplier_name.confidence == confidence


def test_the_supplier_guess_is_not_flagged_low_confidence() -> None:
    # 0.7 is the review threshold (validate/rules.py): at it, not below it.
    from app.pipeline.validate.rules import MIN_FIELD_CONFIDENCE

    assert CONF_SUPPLIER_GUESS >= MIN_FIELD_CONFIDENCE


# --- line items ------------------------------------------------------------------------------


def items(fields: InvoiceFields) -> list[tuple[str | None, ...]]:
    return [
        (item.description, item.quantity, item.unit_price, item.amount)
        for item in fields.line_items
    ]


def test_line_items_under_a_header_until_the_totals() -> None:
    fields = extract(
        "Description  Qty  Unit Price  Amount\n"
        "Office chair  2  150.00  300.00\n"
        "Shipping cartons  5  1.85  9.25\n"
        "\n"
        "Subtotal: 309.25\n"
        "Shipping: 25.00\n"
        "Total Due: 334.25"
    )

    assert items(fields) == [
        ("Office chair", "2", "150.00", "300.00"),
        ("Shipping cartons", "5", "1.85", "9.25"),  # an item, not the shipping charge
    ]
    assert value(fields, "shipping") == "25.00"


@pytest.mark.parametrize(
    ("header", "row", "expected"),
    [
        (
            "Sl  Description  Qty  Rate  Amount",
            "1  Cotton fabric  100 m  250.00  25,000.00",
            ("Cotton fabric", "100 m", "250.00", "25,000.00"),
        ),
        (
            "Item  Hours  Rate  Total",
            "Consulting  12  80.00  960.00",
            ("Consulting", "12", "80.00", "960.00"),
        ),
        (
            "Description  Price  Qty  Amount",
            "Widget  2.50  4  10.00",
            ("Widget", "4", "2.50", "10.00"),
        ),  # columns read in the header's order
        (
            "Particulars  Amount (BDT)",
            "Annual maintenance  12,000.00",
            ("Annual maintenance", None, None, "12,000.00"),
        ),
        (
            "Description  Qty  Unit Price  Amount",
            "A4 Paper 10 50,00 500,00",
            ("A4 Paper", "10", "50,00", "500,00"),
        ),
        (
            "Description  Qty  Unit Price  Amount",
            "Credit: returned toner  2  97.90  -195.80",
            ("Credit: returned toner", "2", "97.90", "-195.80"),
        ),
    ],
)
def test_line_item_layouts(header: str, row: str, expected: tuple[str | None, ...]) -> None:
    assert items(extract(f"{header}\n{row}\nTotal: 1.00")) == [expected]


def test_a_row_with_fewer_numbers_keeps_only_its_amount() -> None:
    fields = extract("Description  Qty  Unit Price  Amount\nSetup fee  500.00\nTotal: 500.00")

    assert items(fields) == [("Setup fee", None, None, "500.00")]  # no qty or price guessed
    assert fields.line_items[0].confidence < 0.7


def test_line_items_continue_on_the_next_page() -> None:
    fields = extract(
        "Description  Qty  Unit Price  Amount\nChair  2  10.00  20.00",
        "Description  Qty  Unit Price  Amount\nDesk  1  50.00  50.00\nTotal: 70.00",
    )

    assert [item.description for item in fields.line_items] == ["Chair", "Desk"]
    assert [item.evidence.page for item in fields.line_items if item.evidence] == [1, 2]


@pytest.mark.parametrize(
    "text",
    [
        "Office chair  2  150.00  300.00\nTotal: 300.00",  # no header: no table
        "Description  Qty  Amount\nPage total: 300.00\nChair  1  5.00",  # totals end it
    ],
)
def test_no_line_items_outside_a_table(text: str) -> None:
    assert extract(text).line_items == []


# --- end to end with normalizing -------------------------------------------------------------


def test_extracted_strings_normalize_like_a_models_answer() -> None:
    fields = extract(
        "ACME Supplies Ltd\n"
        "Invoice No: INV-2026-0042\n"
        "Invoice Date: 2026-11-01\n"
        "Subtotal: 1,000.00\n"
        "VAT 15%: 150.00\n"
        "Total Due: 1,150.00 USD"
    )
    invoice = normalize_invoice(fields)

    assert (invoice.invoice_number, str(invoice.invoice_date)) == ("INV-2026-0042", "2026-11-01")
    assert (str(invoice.subtotal), str(invoice.tax), str(invoice.total)) == (
        "1000.00",
        "150.00",
        "1150.00",
    )
    assert invoice.currency == "USD"
    assert invoice.issues == ()


@pytest.mark.parametrize(
    "text",
    [
        "Lorem ipsum dolor sit amet\n12 34 56\nconsectetur adipiscing elit",
        "rt eres\n~ ii |\nwe 3",  # OCR noise from a photo that isn't an invoice
        "Dear customer,\nThank you for your business.",
    ],
)
def test_nothing_is_extracted_from_text_that_is_not_an_invoice(text: str) -> None:
    fields = extract(text)

    # No supplier guess either: it would turn any photo or letter into an "invoice".
    assert all(f.value is None for f in fields.header().values())
    assert fields.line_items == []


# --- the client ------------------------------------------------------------------------------


def test_result_is_marked_as_rules_and_costs_nothing() -> None:
    result = RulesClient().complete_json(build_request([P(1, "Total: 1.00")]))

    assert result.model == RULES_MODEL
    assert result.usage == LLMUsage()


def test_unsure_page_boundary_gets_the_default_marked_unsure() -> None:
    classifier = LLMPageClassifier(RulesClient())

    answer = classifier(P(1, "INVOICE\nTotal: 5.00"), P(2, "INVOICE\nACME\nTotal: 9.00"))

    assert answer is not None
    assert answer.starts_new_invoice is True  # a title right after a page ending in a total
    assert answer.sure is False  # so the segment still gets SEGMENTATION_UNCERTAIN


def test_unusual_column_headers_are_left_unmapped() -> None:
    assert LLMHeaderMapper(RulesClient())(["Ref", "Amt"]) == {}


def test_an_unknown_request_is_refused() -> None:
    request = LLMRequest(system="", user="", schema={}, purpose="summarize_v1")

    with pytest.raises(LLMRequestError):
        RulesClient().complete_json(request)


def test_provider_setting_picks_the_client() -> None:
    rules = Settings(_env_file=None, llm_provider="rules")
    claude = Settings(_env_file=None, llm_provider="claude", anthropic_api_key="test-key")

    assert isinstance(get_llm_client(rules), RulesClient)
    assert isinstance(get_llm_client(claude), ClaudeClient)


# --- currency codes, taka, "To:", and the table layouts of a real sample invoice -------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Total: $10.00\nAll amounts in AUD", "AUD"),  # printed code settles "$"
        ("Total: $10.00\nPrices in USD or CAD on request", "$"),  # two codes: not settled
        ("Total: $10.00\nRef: INV ABC", "$"),  # codes that "$" can't mean are ignored
        ("মোট: 1,000 টাকা", "টাকা"),
        ("Total: 500 Taka", "Taka"),
        ("Total: Tk 500", "Tk"),
        ("Total: BDT 1,00,000/-", "BDT"),
    ],
)
def test_currency_codes_and_taka(text: str, expected: str) -> None:
    assert value(extract(text), "currency") == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("To:\nTest Business\n123 Somewhere St", "Test Business"),
        ("To: Test Business", "Test Business"),
        ("Pay to: ANZ Bank", None),  # the payee is not the customer
        ("Deliver to: Warehouse 4", None),
        ("Welcome to our shop", None),  # "to" is a label only with its colon
    ],
)
def test_to_label(text: str, expected: str | None) -> None:
    assert value(extract(text), "customer_name") == expected


SLICED_SAMPLE = (  # text layer of a public sample invoice (Sliced Invoices WordPress plugin)
    "Invoice\n"
    "From:\nDEMO - Sliced Invoices\nSuite 5A-1204\n123 Somewhere Street\nYour City AZ 12345\n"
    "admin@slicedinvoices.com\n"
    "Invoice Number INV-3337\nOrder Number 12345\nInvoice Date January 25, 2016\n"
    "Due Date January 31, 2016\nTotal Due $93.50\n"
    "To:\nTest Business\n123 Somewhere St\nMelbourne, VIC 3000\ntest@test.com\n"
    "Hrs/Qty Service Rate/Price Adjust Sub Total\n"
    "1.00 Web Design\n"
    "This is a sample description... $85.00 0.00% $85.00\n"
    "Sub Total $85.00\nTax $8.50\nTotal $93.50\n"
    "ANZ Bank\nACC # 1234 1234\nBSB # 4321 432"
)


def test_sample_invoice_with_quantity_first_and_a_wrapped_row() -> None:
    fields = extract(SLICED_SAMPLE)

    assert {name: f.value for name, f in fields.header().items()} == {
        "invoice_number": "INV-3337",
        "invoice_date": "January 25, 2016",
        "supplier_name": "DEMO - Sliced Invoices",
        "customer_name": "Test Business",
        "subtotal": "$85.00",
        "tax": "$8.50",
        "discount": None,
        "shipping": None,
        "total": "$93.50",
        "currency": "$",
    }
    assert items(fields) == [
        ("Web Design This is a sample description...", "1.00", "$85.00", "$85.00")
    ]
    assert fields.line_items[0].evidence is not None
    assert fields.line_items[0].evidence.quote == (
        "1.00 Web Design\nThis is a sample description... $85.00 0.00% $85.00"
    )


@pytest.mark.parametrize(
    ("header", "row", "expected"),
    [
        (
            "Qty  Description  Unit Price  Amount",
            "3  Toner cartridge  45.00  135.00",
            ("Toner cartridge", "3", "45.00", "135.00"),
        ),
        (
            "#  Qty  Item  Price  Disc  Total",
            "1  2  Chair  50.00  10%  90.00",
            ("Chair", "2", "50.00", "90.00"),
        ),  # the discount column is read past, not kept
    ],
)
def test_columns_before_the_description(
    header: str, row: str, expected: tuple[str | None, ...]
) -> None:
    assert items(extract(f"{header}\n{row}\nTotal: 1.00")) == [expected]


def test_a_misread_row_is_dropped_not_half_kept() -> None:
    # Without the wrapped first line, the numbers don't line up with the header: the
    # description would hold "$85.00 0.00%", a sign the row was misread.
    text = "Hrs/Qty Service Rate/Price Adjust Sub Total\nNotes... $85.00 0.00% $85.00\nTotal: 1.00"

    assert extract(text).line_items == []


# --- Bangla delivery challan -------------------------------------------------------------------


def bn(text: str) -> str:
    """ASCII digits as Bangla digits (written this way so the source stays readable)."""
    return "".join(chr(0x09E6 + int(ch)) if ch.isdigit() else ch for ch in text)


# The printed parts of a real challan layout as Bengali OCR reads them, with the
# handwritten values filled in (ASCII where the writer used them, Bangla elsewhere).
CHALLAN = (
    "Delivery Challan\n"
    "A.H. TRADE\n"
    "এ. এইচ. ট্রেড\n"
    "চট্টগ্রাম অফিস\n"
    + bn("নং 101733 1108, ঢাকা ট্রাঙ্ক রোড, পশ্চিম মাদার বাড়ী, চট্টগ্রাম।\n").replace(bn("101733"), "101733")
    + bn("ফোনঃ 031-2514715, 2514902\n")
    + bn("মোবাইলঃ 01807-073031\n")
    + "প্রেরকের নামঃ আবুল খায়ের স্টীল মেল্টিং লিঃ   তারিখঃ "
    + bn("26/10/25")
    + "\n"
    "ঠিকানাঃ শীতলপুর, চৌধুরী ঘাট, চট্টগ্রাম।\n"
    "প্রাপকের নামঃ RM Depo\n"
    "ঠিকানাঃ\n"
    "ট্রাক নং- Dm Dha-82-0018   ড্রাইভারের নামঃ 01925616420\n"
    "অর্ডার নং   ডি, ও নং 45827637   লাইসেন্স নং\n"
    "সিল নং   মালের বিবরণ   টাকা\n" + bn("(1) 8 এম.এম রড বান্ডেল= কেজি\n")
)


def test_bangla_delivery_challan() -> None:
    fields = extract(CHALLAN)

    assert value(fields, "invoice_number") == "101733"  # not the truck, D.O. or phone no.
    assert value(fields, "invoice_date") == bn("26/10/25")
    assert value(fields, "supplier_name") == "আবুল খায়ের স্টীল মেল্টিং লিঃ"  # sender, "Ltd." kept
    assert value(fields, "customer_name") == "RM Depo"  # receiver
    assert value(fields, "total") is None  # a challan has no prices: nothing invented
    assert fields.line_items == []  # rows with no amounts are not items


@pytest.mark.parametrize(
    ("text", "name", "expected"),
    [
        ("চালান নংঃ " + bn("4521"), "invoice_number", bn("4521")),
        ("তারিখঃ " + bn("01/02/2026"), "invoice_date", bn("01/02/2026")),
        ("মোটঃ " + bn("1,00,000") + " টাকা", "total", bn("1,00,000") + " টাকা"),
        ("ট্রাক নংঃ " + bn("8200"), "invoice_number", None),  # a vehicle number
        ("মোবাইল নংঃ " + bn("01807073031"), "invoice_number", None),
        ("Sender: Abul Khair Steel", "supplier_name", "Abul Khair Steel"),
        ("Consignee: RM Depo", "customer_name", "RM Depo"),
        ("Challan No: DC-7781", "invoice_number", "DC-7781"),
        ("Truck No: DM-DHA-82-0018", "invoice_number", None),
    ],
)
def test_challan_labels(text: str, name: str, expected: str | None) -> None:
    assert value(extract(text), name) == expected


def test_bangla_amounts_normalize() -> None:
    fields = extract("চালান নংঃ " + bn("4521") + "\nমোটঃ ৳ " + bn("1,00,000.00"))
    invoice = normalize_invoice(fields)

    assert invoice.invoice_number_norm == "4521"
    assert str(invoice.total) == "100000.00"
    assert invoice.currency == "BDT"


@pytest.mark.parametrize(
    ("text", "name", "expected"),
    [
        ("নং 10173] ১১০৮, ঢাকা", "invoice_number", None),  # "101733" with its 3 read as "]"
        ("Invoice No: INV-7|", "invoice_number", None),
        ("Invoice No: INV-7.", "invoice_number", "INV-7"),  # a full stop is just punctuation
    ],
)
def test_numbers_glued_to_ocr_junk_are_not_read(text: str, name: str, expected: str | None) -> None:
    assert value(extract(text), name) == expected


@pytest.mark.parametrize(
    "top",
    ["oe S- o~", "re", "ve vweree oeever”", "oe ০০১: o~", "A/<smt—", "} =a Seda"],
)
def test_ocr_noise_is_never_guessed_as_the_supplier(top: str) -> None:
    fields = extract(f"{top}\nInvoice No: 42\nTotal: 10.00")

    assert value(fields, "supplier_name") is None


def test_a_challan_letterhead_is_not_guessed_as_the_sender() -> None:
    fields = extract("A.H. TRADE\nDelivery Challan\nনং 101733")

    assert value(fields, "invoice_number") == "101733"
    assert value(fields, "supplier_name") is None  # the sender has its own label


@pytest.mark.parametrize(
    "line",
    [
        "প্রাপকের নামঃ Al<smt— 17",  # handwriting read as junk
        "Bill To: Glo>bex",
        "Customer: ~~ Initech",
    ],
)
def test_names_with_ocr_junk_are_not_read(line: str) -> None:
    assert value(extract(line), "customer_name") is None


def test_ordinary_names_with_punctuation_still_read() -> None:
    fields = extract("Bill To: O'Neil & Sons (Pvt.) Ltd.")

    assert value(fields, "customer_name") == "O'Neil & Sons (Pvt.) Ltd."
