"""Document kind from the printed title: delivery challans vs invoices."""

from dataclasses import dataclass

import pytest

from app.db.enums import DocumentKind
from app.pipeline.extract.kind import detect_kind


@dataclass(frozen=True)
class P:
    page_no: int
    text: str


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Delivery Challan\nA.H. TRADE", DocumentKind.DELIVERY_CHALLAN),
        ("A.H. TRADE\nDELIVERY CHALLAN\nNo: 101", DocumentKind.DELIVERY_CHALLAN),
        ("এ. এইচ. ট্রেড\nডেলিভারি চালান", DocumentKind.DELIVERY_CHALLAN),
        ("oe o~\nটি Delirvery Challan\nAH. TRADE", DocumentKind.DELIVERY_CHALLAN),  # OCR typo
        ("ABUL KHAIR STEEL\nTRANSPORT CLERANCE", DocumentKind.DELIVERY_CHALLAN),
        ("ABUL KHAIR STEEL\nTRANSPORT CLEARANCE", DocumentKind.DELIVERY_CHALLAN),
        ("চালান\nএ. এইচ. ট্রেড", DocumentKind.DELIVERY_CHALLAN),
        ("INVOICE\nচালান নংঃ 77", DocumentKind.INVOICE),
        ("INVOICE\nACME Ltd\nChallan No: 77", DocumentKind.INVOICE),  # a reference, not a title
        ("মূসক-৬.৩\nকর চালানপত্র", DocumentKind.INVOICE),  # VAT invoice: carries amounts
        ("TAX INVOICE\nTotal: 10.00", DocumentKind.INVOICE),
        ("", DocumentKind.INVOICE),
    ],
)
def test_detect_kind(text: str, kind: DocumentKind) -> None:
    assert detect_kind([P(1, text)]) is kind


def test_only_the_title_area_of_the_first_page_counts() -> None:
    body = "\n".join(f"line {i}" for i in range(20))
    assert detect_kind([P(1, body + "\nDelivery Challan")]) is DocumentKind.INVOICE
    assert detect_kind([P(2, "x"), P(1, "Delivery Challan")]) is DocumentKind.DELIVERY_CHALLAN
    assert detect_kind([]) is DocumentKind.INVOICE
