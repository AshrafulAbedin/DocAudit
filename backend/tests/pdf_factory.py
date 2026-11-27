"""Build small PDFs in tests instead of committing binary fixtures.

Each page is either text (a str, drawn with Helvetica) or a `ScanPage`: one image covering
the page like a scanner's output (flat gray, or a real picture of text for OCR tests),
optionally with a little stamped text.
"""

import io
import zlib
from collections.abc import Sequence
from dataclasses import dataclass, field

from PIL import Image
from pypdf import PdfReader, PdfWriter

LETTER = (612, 792)  # points


@dataclass(frozen=True)
class ScanPage:
    stamp: str = ""  # small text on top of the image (scanner footer)
    image_fraction: float = 1.0  # share of the page width/height the image covers
    # A grayscale picture (e.g. tests.image_factory.text_page) placed at the top of the page,
    # full width, keeping its aspect ratio. None = flat gray.
    image: Image.Image | None = field(default=None, compare=False)


PageSpec = str | ScanPage


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _text_ops(text: str, y: int = 720) -> bytes:
    lines = text.split("\n")
    ops = [f"BT /F1 11 Tf 14 TL 72 {y} Td"]
    ops += [f"({_escape(line)}) Tj T*" for line in lines]
    ops.append("ET")
    return "\n".join(ops).encode("latin-1")


def make_pdf(pages: Sequence[PageSpec], size: tuple[int, int] = LETTER) -> bytes:
    width, height = size
    objects: list[bytes] = []

    def add(obj: bytes) -> int:
        objects.append(obj)
        return len(objects)

    catalog = add(b"")  # filled in below
    page_tree = add(b"")
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    # 2x2 mid-gray image, scaled up to whatever area a ScanPage covers.
    image = add(
        b"<< /Type /XObject /Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceGray"
        b" /BitsPerComponent 8 /Length 4 >>stream\n\x80\x80\x80\x80\nendstream"
    )

    kids = []
    for spec in pages:
        page_image = image
        if isinstance(spec, ScanPage):
            w, h, y = width * spec.image_fraction, height * spec.image_fraction, 0.0
            if spec.image is not None:
                page_image = add(_image_object(spec.image))
                h = w * spec.image.height / spec.image.width
                y = height - h
            content = f"q {w:.2f} 0 0 {h:.2f} 0 {y:.2f} cm /Im1 Do Q\n".encode()
            if spec.stamp:
                content += _text_ops(spec.stamp, y=20)
        else:
            content = _text_ops(spec)
        stream = add(b"<< /Length %d >>stream\n" % len(content) + content + b"\nendstream")
        kids.append(
            add(
                b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R"
                b" /Resources << /Font << /F1 %d 0 R >> /XObject << /Im1 %d 0 R >> >> >>"
                % (page_tree, width, height, stream, font, page_image)
            )
        )

    objects[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % page_tree
    kid_refs = b" ".join(b"%d 0 R" % k for k in kids)
    objects[page_tree - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kid_refs, len(kids))

    out = io.BytesIO()
    out.write(b"%PDF-1.7\n")
    offsets = []
    for number, obj in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % number + obj + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        out.write(b"%010d 00000 n \n" % offset)
    out.write(b"trailer\n<< /Size %d /Root %d 0 R >>\n" % (len(objects) + 1, catalog))
    out.write(b"startxref\n%d\n%%%%EOF\n" % xref)
    return out.getvalue()


def _image_object(picture: Image.Image) -> bytes:
    gray = picture.convert("L")
    data = zlib.compress(gray.tobytes())
    return (
        b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray"
        b" /BitsPerComponent 8 /Filter /FlateDecode /Length %d >>stream\n"
        % (gray.width, gray.height, len(data))
        + data
        + b"\nendstream"
    )


def encrypt_pdf(data: bytes, *, user_password: str, owner_password: str = "owner") -> bytes:
    """RC4-128 (pypdf can do it without extra crypto packages). An empty `user_password`
    gives an owner-password-only PDF that opens without a password."""
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    writer.encrypt(user_password=user_password, owner_password=owner_password, algorithm="RC4-128")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


INVOICE_TEXT = (
    "ACME Supplies Ltd\n"
    "Invoice No: INV-2026-0042\n"
    "Invoice Date: 2026-11-01\n"
    "Subtotal: 1,000.00\n"
    "VAT 15%: 150.00\n"
    "Total Due: 1,150.00 USD"
)
