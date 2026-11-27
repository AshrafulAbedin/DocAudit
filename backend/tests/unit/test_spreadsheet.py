"""Spreadsheet readers: XLSX, XLS, CSV, including hostile and damaged files."""

import io
import zipfile
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

import pytest

from app.db.enums import DocumentErrorCode, FileType
from app.pipeline.ingest import excel, table
from app.pipeline.ingest.csv_file import CsvFile, detect_encoding, sniff_delimiter
from app.pipeline.ingest.errors import (
    CorruptedFileError,
    EncryptedFileError,
    SpreadsheetTooLargeError,
    UnsupportedFileError,
)
from app.pipeline.ingest.spreadsheet import open_spreadsheet
from app.pipeline.ingest.table import Sheet
from tests.sheet_factory import (
    INVOICE_ROWS,
    encrypt_xlsx,
    make_csv,
    make_xls,
    make_xlsx,
    replace_zip_member,
)

WriteFile = Callable[[bytes], Path]

# Real Cyrillic on purpose (an invoice export from a Russian-locale Windows machine).
CYRILLIC_ROWS = [
    ["Клиент", "Счёт", "Сумма"],
    ["ООО Ромашка", "СФ-2026-0042", "1 150,00 руб."],  # noqa: RUF001
]


@pytest.fixture
def write_file(tmp_path: Path) -> WriteFile:
    def write(data: bytes) -> Path:
        path = tmp_path / "upload.bin"
        path.write_bytes(data)
        return path

    return write


def read(path: Path, file_type: FileType, **kwargs: str) -> list[Sheet]:
    with open_spreadsheet(path, file_type, **kwargs) as book:
        sheets = list(book.sheets())
        assert book.sheet_count == len(sheets)
        return sheets


def cells(sheet: Sheet) -> list[list[str]]:
    return [row for _, row in sheet.rows]


# --- XLSX --------------------------------------------------------------------------------


def test_xlsx_reads_every_sheet_with_exact_values(write_file: WriteFile) -> None:
    data = make_xlsx(
        {
            "Invoices": [
                ["ACME export"],
                [],
                ["Invoice No", "Date", "Amount", "VAT", "Paid", "Ref"],
                ["INV-1", date(2026, 11, 1), 1150.5, 0.15, True, "00123"],
                ["INV-2", datetime(2026, 11, 2, 14, 30), 1234.56, 0.075, False, 123],
            ],
            "Notes": [[None, None, "only C1"]],
            "Empty": [],
            "Secret": [["internal"]],
        },
        hidden=["Secret"],
        formats={
            ("Invoices", "D4"): "0%",
            ("Invoices", "D5"): "0.0%",
            ("Invoices", "C4"): "#,##0.00",
        },
    )

    invoices, notes, empty, secret = read(write_file(data), FileType.XLSX)

    assert invoices.name == "Invoices" and not invoices.hidden
    assert invoices.rows == [
        (1, ["ACME export"]),
        (3, ["Invoice No", "Date", "Amount", "VAT", "Paid", "Ref"]),
        (4, ["INV-1", "2026-11-01", "1150.5", "15%", "TRUE", "00123"]),
        (5, ["INV-2", "2026-11-02 14:30:00", "1234.56", "7.5%", "FALSE", "123"]),
    ]
    assert notes.rows == [(1, ["", "", "only C1"])]
    assert empty.rows == []
    assert (secret.name, secret.hidden, cells(secret)) == ("Secret", True, [["internal"]])


def test_xlsx_formula_without_saved_result_stays_empty(write_file: WriteFile) -> None:
    """openpyxl-written files have no cached formula results; we never compute one."""
    data = make_xlsx({"S": [[2, "=A1*2"]]})

    (sheet,) = read(write_file(data), FileType.XLSX)

    assert cells(sheet) == [["2"]]


def test_password_protected_xlsx_is_recognised(write_file: WriteFile) -> None:
    """It's an OLE2 container, so upload labels it XLS: the XLS reader must catch it."""
    data = encrypt_xlsx(make_xlsx({"S": [["secret data"]]}))
    assert data.startswith(b"\xd0\xcf\x11\xe0")

    with pytest.raises(EncryptedFileError) as info:
        read(write_file(data), FileType.XLS)

    assert info.value.code is DocumentErrorCode.ENCRYPTED_FILE
    assert info.value.message == "The file is password-protected"


def test_xml_entity_bomb_is_refused(write_file: WriteFile) -> None:
    """'Billion laughs': a few hundred bytes of XML expanding to gigabytes. defusedxml
    refuses DTD entities outright."""
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
        b'<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">'
        b'<!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">]>'
        b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        b'<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>&lol3;</t></is></c></row>'
        b"</sheetData></worksheet>"
    )
    data = replace_zip_member(make_xlsx({"S": [["x"]]}), "xl/worksheets/sheet1.xml", bomb)

    with pytest.raises(CorruptedFileError):
        read(write_file(data), FileType.XLSX)


def test_zip_bomb_is_refused_before_decompressing(write_file: WriteFile) -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml", b"<workbook/>")
        archive.writestr("xl/worksheets/sheet1.xml", b"\0" * (20 * 1024 * 1024))  # ~20 KB zipped
    assert len(out.getvalue()) < 100_000

    with pytest.raises(SpreadsheetTooLargeError):
        read(write_file(out.getvalue()), FileType.XLSX)


def test_declared_size_limit(write_file: WriteFile, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(excel, "MAX_UNCOMPRESSED_BYTES", 1000)

    with pytest.raises(SpreadsheetTooLargeError):
        read(write_file(make_xlsx({"S": [["x" * 2000]]})), FileType.XLSX)


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"PK\x03\x04 not really a zip", id="broken zip"),
        pytest.param(
            replace_zip_member(make_xlsx({"S": [["x"]]}), "xl/workbook.xml", b"<not-closed"),
            id="malformed workbook xml",
        ),
        pytest.param(
            replace_zip_member(make_xlsx({"S": [["x"]]}), "xl/worksheets/sheet1.xml", b"<oops"),
            id="malformed sheet xml",
        ),
    ],
)
def test_damaged_xlsx_is_rejected(write_file: WriteFile, data: bytes) -> None:
    with pytest.raises(CorruptedFileError) as info:
        read(write_file(data), FileType.XLSX)

    assert info.value.code is DocumentErrorCode.CORRUPTED_FILE


def test_too_many_cells(write_file: WriteFile, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(table, "MAX_CELLS", 5)
    data = make_xlsx({"A": [["1", "2", "3"]], "B": [["4", "5", "6"]]})  # budget is per file

    with pytest.raises(SpreadsheetTooLargeError, match="more than 5 cells"):
        read(write_file(data), FileType.XLSX)


def test_too_many_sheets(write_file: WriteFile, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(table, "MAX_SHEETS", 2)

    with pytest.raises(SpreadsheetTooLargeError, match="more than 2 sheets"):
        read(write_file(make_xlsx({"A": [], "B": [], "C": []})), FileType.XLSX)


# --- XLS ---------------------------------------------------------------------------------


def test_xls_reads_every_sheet_with_exact_values(write_file: WriteFile) -> None:
    data = make_xls(
        {
            "Invoices": [
                ["Invoice No", "Date", "Amount", "VAT", "Paid"],
                ["INV-1", date(2026, 11, 1), 1150.5, 0.15, True],
                ["INV-2", None, 1234.56, 0.2, False],
            ],
            "Empty": [],
        },
        formats={
            ("Invoices", 1, 1): "YYYY-MM-DD",
            ("Invoices", 1, 3): "0%",
            ("Invoices", 2, 3): "0%",
        },
    )

    invoices, empty = read(write_file(data), FileType.XLS)

    assert invoices.name == "Invoices"
    assert invoices.rows == [
        (1, ["Invoice No", "Date", "Amount", "VAT", "Paid"]),
        (2, ["INV-1", "2026-11-01", "1150.5", "15%", "TRUE"]),
        (3, ["INV-2", "", "1234.56", "20%", "FALSE"]),
    ]
    assert empty.rows == []


def test_ole2_file_that_is_not_a_workbook(write_file: WriteFile) -> None:
    """A Word .doc shares the XLS container; without an encrypted package it's unsupported."""
    error = excel._xls_open_error("Can't find workbook in OLE2 compound document", write_file(b"x"))

    assert isinstance(error, UnsupportedFileError)
    assert error.code is DocumentErrorCode.UNSUPPORTED_TYPE


def test_encrypted_legacy_xls_message_maps_to_encrypted(write_file: WriteFile) -> None:
    assert isinstance(
        excel._xls_open_error("Workbook is encrypted", write_file(b"x")), EncryptedFileError
    )


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600, id="ole2 header only"),
        pytest.param(make_xls({"S": [["x"] * 3] * 50})[:1500], id="truncated"),
    ],
)
def test_damaged_xls_is_rejected(write_file: WriteFile, data: bytes) -> None:
    with pytest.raises(CorruptedFileError):
        read(write_file(data), FileType.XLS)


# --- CSV ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "encoding", "source"),
    [
        pytest.param(make_csv(INVOICE_ROWS), "utf-8", "utf-8", id="utf-8"),
        pytest.param(b"\xef\xbb\xbf" + make_csv(INVOICE_ROWS), "utf-8-sig", "bom", id="utf-8 bom"),
        pytest.param(make_csv(INVOICE_ROWS, encoding="utf-16"), "utf-16", "bom", id="utf-16 bom"),
        pytest.param(
            make_csv([["Kunde", "Betrag"], ["Café Müller", "1.150,00 €"]], encoding="cp1252"),
            "cp1252",
            "fallback",
            id="cp1252 (Excel on Western Windows)",
        ),
        pytest.param(
            make_csv(CYRILLIC_ROWS * 3, encoding="cp1251"),
            "cp1251",
            "detected",
            id="cp1251 cyrillic",
        ),
    ],
)
def test_csv_encoding(write_file: WriteFile, data: bytes, encoding: str, source: str) -> None:
    path = write_file(data)

    assert detect_encoding(path, "cp1252") == (encoding, source)
    (sheet,) = read(path, FileType.CSV)
    assert "�" not in sheet.rows[1][1][0]
    assert sheet.info["encoding"] == encoding


def test_csv_text_is_decoded_correctly(write_file: WriteFile) -> None:
    rows = [["Kunde", "Betrag"], ["Café Müller", "1.150,00 €"]]

    (sheet,) = read(write_file(make_csv(rows, delimiter=";", encoding="cp1252")), FileType.CSV)

    assert cells(sheet) == rows


def test_csv_fallback_encoding_is_configurable(write_file: WriteFile) -> None:
    """Polish cp1250 can't be told apart from cp1252 reliably: the setting decides."""
    rows = [["Klient", "Kwota"], ["Łódź Spółka", "1 150,00 zł"]]

    (sheet,) = read(
        write_file(make_csv(rows, encoding="cp1250")), FileType.CSV, csv_fallback_encoding="cp1250"
    )

    assert cells(sheet) == rows


def test_undecodable_bytes_are_marked_not_guessed(write_file: WriteFile) -> None:
    data = b"Name,Amount\r\nAC\x81ME,10\r\n"  # 0x81 is undefined in cp1252

    (sheet,) = read(write_file(data), FileType.CSV)

    assert cells(sheet)[1] == ["AC�ME", "10"]
    assert sheet.info["undecodable_chars"] == 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a,b,c\n1,2,3\n", (",", False)),
        ("a;b;c\n1;2;3\n", (";", False)),
        ("a\tb\tc\n1\t2\t3\n", ("\t", False)),
        ("a|b|c\n1|2|3\n", ("|", False)),
        # European decimals: a comma in every amount, but only ";" gives steady columns
        ("Rechnung;Betrag;MwSt\nRE-1;1.150,00;150,00\nRE-2;99,50;15,92\n", (";", False)),
        ('name,note\n"ACME; Inc","a; b; c"\n"Globex","x"\n', (",", False)),  # quoted ;
        ("sep=;\na;b\n1;2\n", (";", True)),  # Excel's delimiter hint line
    ],
)
def test_sniff_delimiter(text: str, expected: tuple[str, bool]) -> None:
    assert sniff_delimiter(text) == expected


def test_csv_with_sep_line_and_quoted_newlines(write_file: WriteFile) -> None:
    data = (
        b"sep=;\r\nInvoice;Note;Amount\r\n"
        b'INV-1;"two\r\nlines; really";1150,50\r\n'
        b"\r\n"
        b"INV-2;;99,50\r\n"
    )

    (sheet,) = read(write_file(data), FileType.CSV)

    assert sheet.info["delimiter"] == ";"
    assert sheet.rows == [
        (1, ["Invoice", "Note", "Amount"]),
        (2, ["INV-1", "two\r\nlines; really", "1150,50"]),
        (4, ["INV-2", "", "99,50"]),  # record 3 was blank
    ]


def test_csv_keeps_values_as_written(write_file: WriteFile) -> None:
    data = make_csv([["Ref", "Amount", "Date"], ["00123", "1,150.00", "01/11/2026"]])

    (sheet,) = read(write_file(data), FileType.CSV)

    assert cells(sheet)[1] == ["00123", "1,150.00", "01/11/2026"]


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"   \r\n\r\n", id="only whitespace"),
        pytest.param(b"a,b\r\n" + b'"' + b"x" * 200_000 + b'",1\r\n', id="field over 128 KB"),
    ],
)
def test_unusable_csv_is_rejected(write_file: WriteFile, data: bytes) -> None:
    with pytest.raises(CorruptedFileError):
        read(write_file(data), FileType.CSV)


def test_csv_reader_is_a_single_sheet(write_file: WriteFile) -> None:
    book = CsvFile(write_file(make_csv(INVOICE_ROWS)))

    assert book.sheet_count == 1
    (sheet,) = book.sheets()
    assert sheet.name is None
