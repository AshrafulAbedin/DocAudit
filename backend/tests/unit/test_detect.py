import io
import zipfile

import pytest

from app.db.enums import FileType
from app.pipeline.ingest.detect import (
    CSV,
    CSV_SAMPLE_SIZE,
    JPEG,
    PDF,
    PNG,
    TIFF,
    XLS,
    XLSX,
    DetectedType,
    detect_file_type,
    looks_like_csv,
    sniff_signature,
)


def make_zip(*names: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.writestr(name, "<x/>")
    return buffer.getvalue()


def detect(data: bytes) -> DetectedType | None:
    return detect_file_type(io.BytesIO(data))


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        pytest.param(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj", PDF, id="pdf"),
        pytest.param(b"\x00" * 100 + b"%PDF-1.4\n", PDF, id="pdf-with-leading-junk"),
        pytest.param(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", PNG, id="png"),
        pytest.param(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00", JPEG, id="jpeg-jfif"),
        pytest.param(b"\xff\xd8\xff\xe1\x00\x10Exif\x00", JPEG, id="jpeg-exif"),
        pytest.param(b"II*\x00\x08\x00\x00\x00", TIFF, id="tiff-little-endian"),
        pytest.param(b"MM\x00*\x00\x00\x00\x08", TIFF, id="tiff-big-endian"),
        pytest.param(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 504, XLS, id="xls-ole2"),
    ],
)
def test_signatures(data: bytes, expected: DetectedType) -> None:
    assert sniff_signature(data) == expected
    assert detect(data) == expected


def test_pdf_marker_after_first_kilobyte_is_not_a_pdf() -> None:
    assert sniff_signature(b" " * 2000 + b"%PDF-1.4") is None


def test_xlsx_is_a_zip_with_a_workbook() -> None:
    data = make_zip("[Content_Types].xml", "xl/workbook.xml", "xl/worksheets/sheet1.xml")

    assert sniff_signature(data) is None  # a signature alone can't tell
    assert detect(data) == XLSX


@pytest.mark.parametrize(
    "names",
    [
        pytest.param(("[Content_Types].xml", "word/document.xml"), id="docx"),
        pytest.param(("readme.txt",), id="plain-zip"),
    ],
)
def test_other_zips_are_rejected(names: tuple[str, ...]) -> None:
    assert detect(make_zip(*names)) is None


def test_truncated_zip_is_rejected() -> None:
    data = make_zip("xl/workbook.xml")

    assert detect(data[: len(data) // 2]) is None


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(
            "invoice,date,total\nINV-1,2024-01-02,10.00\nINV-2,2024-01-03,20.50\n", id="comma"
        ),
        pytest.param(
            "invoice;date;total\nINV-1;02.01.2024;10,00\nINV-2;03.01.2024;20,50\n", id="semicolon"
        ),
        pytest.param("invoice\tdate\ttotal\nINV-1\t2024-01-02\t10.00\n", id="tab"),
        pytest.param("invoice|total\nINV-1|10.00\nINV-2|20.50\n", id="pipe"),
        pytest.param('supplier,total\n"Acme, Ltd",10.00\n"Beta, Inc",20.00\n', id="quoted-commas"),
        pytest.param("a,b\r\n1,2\r\n3,4\r\n", id="crlf"),
    ],
)
def test_csv_variants(text: str) -> None:
    assert detect(text.encode()) == CSV


@pytest.mark.parametrize(
    ("encoding", "prefix"),
    [
        pytest.param("utf-8", b"\xef\xbb\xbf", id="utf8-bom"),
        pytest.param("utf-16-le", b"\xff\xfe", id="utf16-le-bom"),
        pytest.param("utf-16-be", b"\xfe\xff", id="utf16-be-bom"),
        pytest.param("cp1252", b"", id="cp1252"),
    ],
)
def test_csv_encodings(encoding: str, prefix: bytes) -> None:
    text = "Lieferant;Betrag\nMüller GmbH;12,50 €\nCafé Crème;7,00 €\n"

    assert detect(prefix + text.encode(encoding)) == CSV


def test_csv_cut_mid_row_at_sample_boundary() -> None:
    row = "INV-00001,Müller GmbH,1234.56\n"
    data = ("invoice,supplier,total\n" + row * (CSV_SAMPLE_SIZE // len(row) + 10)).encode()

    assert len(data) > CSV_SAMPLE_SIZE
    assert detect(data) == CSV


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b"\x00\x01\x02\x03\xfe\xfd" * 100, id="binary-junk"),
        pytest.param(
            b"Dear supplier, thanks for the invoice.\n"
            b"We will pay it next week, as agreed, unless something comes up.\n"
            b"Regards\n",
            id="prose-txt",
        ),
        pytest.param(b"just one line, no rows", id="single-line"),
        pytest.param(b"one\ntwo\nthree\n", id="single-column"),
        pytest.param(b"GIF89a\x01\x00\x01\x00", id="gif"),
        pytest.param(b"<html><body>hi</body></html>\n<p>x</p>\n", id="html"),
    ],
)
def test_unsupported_content_is_rejected(data: bytes) -> None:
    assert detect(data) is None


def test_text_renamed_to_pdf_is_rejected() -> None:
    """The extension is irrelevant: only the bytes count."""
    assert detect(b"This is a plain text note, not a PDF.\nSecond line here.\n") is None


def test_detect_restores_stream_position() -> None:
    stream = io.BytesIO(b"junk" + b"%PDF-1.7 rest")
    stream.seek(4)

    assert detect_file_type(stream) == PDF
    assert stream.tell() == 4


def test_detected_types_map_to_db_enum() -> None:
    assert {t.file_type for t in (PDF, PNG, JPEG, TIFF, XLSX, XLS, CSV)} == set(FileType)


def test_looks_like_csv_rejects_ragged_rows() -> None:
    ragged = b"a,b,c\n1,2\n3\n4,5,6,7\n8\n"

    assert looks_like_csv(ragged) is False
