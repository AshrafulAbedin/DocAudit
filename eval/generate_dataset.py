# ruff: noqa: E402  (backend goes on sys.path before its imports)
"""Build the evaluation dataset: synthetic invoices with exact ground truth.

    cd backend && uv run python ../eval/generate_dataset.py [--count 60] [--seed 7]

Deterministic for a seed, so the same set can be regenerated anywhere. Writes eval/data/:

    files/...            the documents (text PDFs, degraded scans, multi-invoice PDF,
                         spreadsheets, corrupted files)
    manifest.json        per file: kind, expected outcome (completed / error code), and the
                         ground truth of each invoice in it (typed values: money as strings,
                         ISO dates, ISO currency), plus the rule codes that must be raised

Coverage (PLAN.md §7): 3 layouts, USD / EUR / GBP / BDT (lakh grouping), US / European /
Indian number formats, several date formats, missing customer / tax, credit notes, degraded
scans (skew, blur, noise, JPEG, TIFF), a multi-invoice PDF, XLSX + CSV registers, corrupted /
encrypted / empty / mislabelled files, and injected errors (wrong total, wrong line amount,
duplicate invoice).

Values are printed the way the layout's locale prints them; the ground truth is the typed
value a correct extraction must end with. An injected wrong total stays in the ground truth
as printed (extraction must report what is printed) and adds TOTAL_MISMATCH to the expected
rules.
"""

import argparse
import json
import random
import shutil
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from tests.image_factory import encode, multi_frame_tiff, text_page
from tests.pdf_factory import ScanPage, encrypt_pdf, make_pdf
from tests.sheet_factory import make_csv, make_xlsx

OUT = Path(__file__).resolve().parent / "data"
CENT = Decimal("0.01")

SUPPLIERS = [
    "ACME Supplies Ltd",
    "Northwind Office Supply GmbH",
    "Globex Trading LLC",
    "Dhaka Paper House Ltd",
    "Chittagong Steel Traders",
    "Bengal Print & Pack (Pvt.) Ltd",
    "Initech Consulting Inc",
    "Umbrella Logistics BV",
    "Stark Components plc",
    "Wayne Facilities Co",
    "Sylhet Tea Exports Ltd",
    "Hooli Cloud Services",
]
CUSTOMERS = [
    "CareGuide BD",
    "Northwind Traders",
    "Contoso Retail",
    "Fabrikam Foods",
    "Tailspin Toys",
]
ITEMS = [
    ("A4 Paper (box)", Decimal("24.50")),
    ("Toner HP 26A", Decimal("89.00")),
    ("Office chair", Decimal("145.00")),
    ("Consulting services (hour)", Decimal("120.00")),
    ("Steel rod 12mm (ton)", Decimal("860.00")),
    ("Shipping cartons", Decimal("1.85")),
    ("USB-C cable", Decimal("7.99")),
    ("Printer maintenance", Decimal("300.00")),
    ("Green tea (kg)", Decimal("18.40")),
    ("Cloud storage (TB/month)", Decimal("23.00")),
]
# currency → (code printed, symbol printed or None, number format, price multiplier)
CURRENCIES = {
    # "US$", not "$": a bare "$" is used by many currencies, and the pipeline rightly
    # refuses to guess which one (UNKNOWN_CURRENCY).
    "USD": ("USD", "US$", "us", Decimal(1)),
    "EUR": ("EUR", None, "eu", Decimal(1)),
    "GBP": ("GBP", "£", "us", Decimal(1)),
    "BDT": ("BDT", "Tk", "in", Decimal(110)),
}


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def fmt_number(value: Decimal, style: str) -> str:
    """1234567.5 → us "1,234,567.50", eu "1.234.567,50", in "12,34,567.50"."""
    sign = "-" if value < 0 else ""
    whole, cents = f"{abs(money(value)):.2f}".split(".")
    if style == "in" and len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        grouped = ",".join(groups) + "," + tail
    else:
        grouped = f"{int(whole):,}"
    if style == "eu":
        return sign + grouped.replace(",", ".") + "," + cents
    return sign + grouped + "." + cents


def fmt_date(value: date, style: str) -> str:
    return {
        "iso": value.isoformat(),
        "dmy": value.strftime("%d/%m/%Y"),
        "dot": value.strftime("%d.%m.%Y"),
        "long": value.strftime("%d %B %Y").lstrip("0"),
        "us_long": value.strftime("%B %d, %Y"),
    }[style]


@dataclass
class Line:
    description: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal


@dataclass
class Truth:
    """What a correct extraction ends with (typed; money as strings)."""

    invoice_number: str
    invoice_date: str
    supplier_name: str
    customer_name: str | None
    subtotal: str | None
    tax: str | None
    discount: str | None
    shipping: str | None
    total: str
    currency: str
    line_items: list[dict[str, str]]
    expected_rules: list[str] = field(default_factory=list)
    credit_note: bool = False


@dataclass
class Invoice:
    truth: Truth
    lines_text: list[str]  # the page, line by line

    @property
    def text(self) -> str:
        return "\n".join(self.lines_text)


def make_invoice(rng: random.Random, n: int, *, error: str | None = None) -> Invoice:
    currency = rng.choice(list(CURRENCIES))
    code, symbol, style, scale = CURRENCIES[currency]
    layout = rng.choice("ABC")
    supplier = rng.choice(SUPPLIERS)
    customer = rng.choice(CUSTOMERS) if rng.random() > 0.2 else None
    issued = date(2026, 1, 1) + timedelta(days=rng.randrange(0, 300))
    date_style = {
        "A": rng.choice(["iso", "long"]),
        "B": "dot" if style == "eu" else "dmy",
        "C": "us_long",
    }[layout]
    if style == "eu" and layout == "C":
        date_style = "iso"
    number = {
        "A": f"INV-2026-{n:04d}",
        "B": f"{supplier[:2].upper()}/{issued:%y}/{n:05d}",
        "C": f"{10200 + n}",
    }[layout]
    credit = rng.random() < 0.05
    sign = Decimal(-1) if credit else Decimal(1)

    lines: list[Line] = []
    for description, price in rng.sample(ITEMS, rng.randint(1, 5)):
        quantity = Decimal(rng.choice([1, 2, 3, 5, 10, 12, 25]))
        unit = money(price * scale * Decimal(rng.choice(["0.9", "1", "1.1"])))
        lines.append(Line(description, quantity, unit, money(quantity * unit) * sign))
    if error == "line":
        bad = lines[0]
        bad.amount = bad.amount + money(Decimal("10") * scale)
    subtotal = sum((ln.amount for ln in lines), Decimal(0))
    rate = rng.choice([Decimal(0), Decimal(5), Decimal("7.5"), Decimal(15)])
    tax = money(subtotal * rate / 100) if rate else None
    discount = money(subtotal * Decimal("0.05")) if rng.random() < 0.15 and not credit else None
    shipping = (
        money(Decimal(rng.choice([15, 25, 40])) * scale)
        if rng.random() < 0.2 and not credit
        else None
    )
    total = subtotal + (tax or 0) - (discount or 0) + (shipping or 0)
    if error == "total":
        total = total + money(Decimal("10") * scale)

    def amount(value: Decimal) -> str:
        return fmt_number(value, style)

    head = {
        "A": [
            "INVOICE" if not credit else "CREDIT NOTE",
            supplier,
            f"Invoice No: {number}",
            f"Date: {fmt_date(issued, date_style)}",
        ],
        "B": [
            supplier,
            "TAX INVOICE" if not credit else "CREDIT NOTE",
            f"Invoice #: {number}",
            f"Invoice Date: {fmt_date(issued, date_style)}",
        ],
        "C": [
            f"{supplier} - Bill",
            f"Bill No: {number}",
            f"Issued: {fmt_date(issued, date_style)}",
        ],
    }[layout]
    if customer:
        head.append(f"{'Bill To' if layout != 'B' else 'Customer'}: {customer}")
    body = ["", "Description  Qty  Unit Price  Amount"]
    body += [
        f"{ln.description}  {ln.quantity}  {amount(ln.unit_price)}  {amount(ln.amount)}"
        for ln in lines
    ]
    body.append("")
    body.append(f"Subtotal: {amount(subtotal)}")
    if tax is not None:
        body.append(f"VAT {rate.normalize()}%: {amount(tax)}")
    if discount is not None:
        body.append(f"Discount: -{amount(discount)}")
    if shipping is not None:
        body.append(f"Shipping: {amount(shipping)}")
    shown_total = f"{symbol} {amount(total)}" if symbol else f"{amount(total)} {code}"
    if layout == "C" and symbol is None:
        shown_total = f"{code} {amount(total)}"
    body.append(f"{'Total Due' if layout != 'C' else 'Grand Total'}: {shown_total}")
    body.append("Payable within 30 days. Thank you for your business.")

    rules = []
    if error == "total":
        rules.append("TOTAL_MISMATCH")
    if error == "line":
        # The printed subtotal adds up the printed (wrong) lines: only the line math fails.
        rules.append("LINE_AMOUNT_MISMATCH")
    truth = Truth(
        invoice_number=number,
        invoice_date=issued.isoformat(),
        supplier_name=supplier,
        customer_name=customer,
        subtotal=str(money(subtotal)),
        tax=str(tax) if tax is not None else None,
        discount=str(discount) if discount is not None else None,
        shipping=str(shipping) if shipping is not None else None,
        total=str(money(total)),
        currency=currency,
        line_items=[
            {
                "description": ln.description,
                "quantity": str(ln.quantity),
                "unit_price": str(ln.unit_price),
                "amount": str(ln.amount),
            }
            for ln in lines
        ],
        expected_rules=rules,
        credit_note=credit,
    )
    return Invoice(truth, head + body)


def scan_size(invoice: Invoice) -> tuple[float, float]:
    """Tall enough for every line: text_page starts 0.5 in down, one line per 0.25 in."""
    return (8.5, 0.5 + 0.25 * len(invoice.lines_text) + 0.5)


def scan(invoice: Invoice, rng: random.Random, fmt: str) -> bytes:
    page = text_page(
        invoice.lines_text,
        dpi=200,
        size_in=scan_size(invoice),
        angle=rng.choice([0, 0.7, -1.2, 2.0]),
        noise=rng.choice([0, 8, 15]),
        blur=rng.choice([0, 0.6, 1.0]),
        shade=rng.random() < 0.3,
    )
    if fmt == "JPEG":
        return encode(page, "JPEG", quality=rng.choice([45, 65, 85]))
    return multi_frame_tiff([page], dpi=200)


def build(count: int, seed: int) -> dict[str, Any]:
    rng = random.Random(seed)  # noqa: S311  (seeded on purpose: the dataset must be reproducible)
    files_dir = OUT / "files"
    if files_dir.exists():
        shutil.rmtree(files_dir)
    files_dir.mkdir(parents=True)
    entries: list[dict[str, Any]] = []

    def write(name: str, data: bytes, kind: str, invoices: list[Invoice], **extra: Any) -> None:
        (files_dir / name).write_bytes(data)
        entries.append(
            {
                "file": f"files/{name}",
                "kind": kind,
                "expected_status": extra.pop("expected_status", "processed"),
                "invoices": [asdict(inv.truth) for inv in invoices],
                **extra,
            }
        )

    n = 0
    singles: list[Invoice] = []
    for i in range(count):
        n += 1
        error = "total" if i % 10 == 3 else "line" if i % 20 == 7 else None
        invoice = make_invoice(rng, n, error=error)
        singles.append(invoice)
        if i % 5 == 4:  # every fifth: a degraded scan
            fmt = "JPEG" if i % 2 else "TIFF"
            write(
                f"scan_{n:03d}.{'jpg' if fmt == 'JPEG' else 'tif'}",
                scan(invoice, rng, fmt),
                "scan",
                [invoice],
            )
        elif i % 7 == 6:  # a scan inside a PDF (image page, no text layer)
            image = text_page(invoice.lines_text, dpi=200, size_in=scan_size(invoice), noise=6)
            write(
                f"scanned_pdf_{n:03d}.pdf",
                make_pdf([ScanPage(image=image)]),
                "scanned_pdf",
                [invoice],
            )
        else:
            write(f"invoice_{n:03d}.pdf", make_pdf([invoice.text]), "text_pdf", [invoice])

    # Duplicates: the same invoice sent again in its own file (second copy must be flagged).
    for original in singles[:3]:
        copy = Invoice(
            Truth(**{**asdict(original.truth), "expected_rules": ["DUPLICATE_INVOICE"]}),
            original.lines_text,
        )
        copy.truth.line_items = original.truth.line_items
        write(
            f"duplicate_of_{original.truth.invoice_number.replace('/', '-')}.pdf",
            make_pdf([copy.text + "\n(copy sent again)"]),
            "duplicate",
            [copy],
        )

    # One PDF with several invoices, each on its own page(s): segmentation + throughput.
    batch = [make_invoice(rng, (n := n + 1)) for _ in range(12)]
    write("multi_invoice_batch.pdf", make_pdf([inv.text for inv in batch]), "multi_invoice", batch)

    # A register (accounting export) of some of the singles, as XLSX and CSV.
    register = singles[10:20]
    rows = [("Invoice No", "Vendor", "Date", "Amount", "Currency")]
    rows += [
        (
            inv.truth.invoice_number,
            inv.truth.supplier_name,
            inv.truth.invoice_date,
            inv.truth.total,
            inv.truth.currency,
        )
        for inv in register
    ]
    register_truth = [
        Invoice(
            Truth(
                t.invoice_number,
                t.invoice_date,
                t.supplier_name,
                None,
                None,
                None,
                None,
                None,
                t.total,
                t.currency,
                [],
            ),
            [],
        )
        for t in (inv.truth for inv in register)
    ]
    write(
        "register.xlsx", make_xlsx({"Register": rows}), "spreadsheet", register_truth, register=True
    )
    # The same export uploaded again (as CSV): every row is a duplicate of the XLSX's. (Rows
    # are never duplicates of the PDFs they list: comparing those is cross-verification.)
    again = [
        Invoice(Truth(**{**asdict(t.truth), "expected_rules": ["DUPLICATE_INVOICE"]}), [])
        for t in register_truth
    ]
    write("register.csv", make_csv(rows, delimiter=";"), "spreadsheet", again, register=True)

    # Files that must fail cleanly, with the code they must fail with.
    good = make_pdf([singles[0].text])
    write(
        "corrupted_truncated.pdf",
        good[: len(good) // 2],
        "corrupted",
        [],
        expected_status="CORRUPTED_FILE",
    )
    write(
        "encrypted.pdf",
        encrypt_pdf(good, user_password="secret"),  # noqa: S106 (a test file's password)
        "corrupted",
        [],
        expected_status="ENCRYPTED_PDF",
    )
    write("zero_bytes.pdf", b"", "corrupted", [], expected_status="EMPTY_FILE")
    # Wrong extension: the type comes from the content. A PNG named .pdf is read as an image;
    # bytes of no supported type are refused. (Plain text lines would be a valid CSV.)
    renamed = make_invoice(rng, (n := n + 1))
    picture = text_page(renamed.lines_text, dpi=200, size_in=scan_size(renamed))
    write("photo_named_as.pdf", encode(picture, "PNG"), "wrong_extension", [renamed])
    write(
        "unknown_binary.pdf",
        bytes(range(256)) * 8,
        "corrupted",
        [],
        expected_status="UNSUPPORTED_TYPE",
    )

    manifest = {"seed": seed, "count": count, "generated": "deterministic", "files": entries}
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    manifest = build(args.count, args.seed)
    kinds: dict[str, int] = {}
    for entry in manifest["files"]:
        kinds[entry["kind"]] = kinds.get(entry["kind"], 0) + 1
    invoices = sum(len(e["invoices"]) for e in manifest["files"])
    print(f"{len(manifest['files'])} files, {invoices} invoices: {kinds} -> {OUT}")


if __name__ == "__main__":
    main()
