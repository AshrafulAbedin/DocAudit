"""File type detection by content (magic bytes), never by extension (AGENTS.md rule 9).

sniff_signature(head)   pure function on the first bytes; for types with a fixed signature
detect_file_type(f)     full check on a seekable stream: also confirms that a ZIP is
                        really an XLSX and that signature-less text is really a CSV
"""

import csv
import zipfile
from dataclasses import dataclass
from typing import BinaryIO

from app.db.enums import FileType

HEAD_SIZE = 8 * 1024  # bytes read for signatures
CSV_SAMPLE_SIZE = 64 * 1024  # bytes read to judge a CSV
PDF_HEADER_WINDOW = 1024  # the spec lets "%PDF-" appear anywhere in the first 1 KB

# OLE2 / Compound File Binary: legacy .xls (also .doc/.ppt; those are rejected when xlrd
# fails to open them in the ingest step and end as `failed`, not as a crash).
OLE2_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ZIP_SIGNATURE = b"PK\x03\x04"
XLSX_MARKER = "xl/workbook.xml"

CSV_DELIMITERS = ",;\t|"
CSV_MIN_ROWS = 2
CSV_MIN_COLUMNS = 2
CSV_CONSISTENT_ROW_RATIO = 0.8  # this share of rows must have the dominant column count


@dataclass(frozen=True, slots=True)
class DetectedType:
    file_type: FileType
    mime_type: str
    extension: str  # used for the storage key suffix, never taken from the user's filename


PDF = DetectedType(FileType.PDF, "application/pdf", "pdf")
PNG = DetectedType(FileType.IMAGE, "image/png", "png")
JPEG = DetectedType(FileType.IMAGE, "image/jpeg", "jpg")
TIFF = DetectedType(FileType.TIFF, "image/tiff", "tiff")
XLSX = DetectedType(
    FileType.XLSX, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"
)
XLS = DetectedType(FileType.XLS, "application/vnd.ms-excel", "xls")
CSV = DetectedType(FileType.CSV, "text/csv", "csv")

_SIGNATURES: tuple[tuple[bytes, DetectedType], ...] = (
    (b"\x89PNG\r\n\x1a\n", PNG),
    (b"\xff\xd8\xff", JPEG),
    (b"II*\x00", TIFF),  # little-endian TIFF
    (b"MM\x00*", TIFF),  # big-endian TIFF
    (OLE2_SIGNATURE, XLS),
)


def sniff_signature(head: bytes) -> DetectedType | None:
    """Type from a fixed signature in the first bytes. ZIP and CSV need `detect_file_type`."""
    if b"%PDF-" in head[:PDF_HEADER_WINDOW]:
        return PDF
    for signature, detected in _SIGNATURES:
        if head.startswith(signature):
            return detected
    return None


def detect_file_type(stream: BinaryIO) -> DetectedType | None:
    """Detect the type of a seekable binary stream. Restores the stream position.

    Returns None for anything unsupported (including empty input).
    """
    start = stream.tell()
    try:
        head = stream.read(HEAD_SIZE)
        if not head:
            return None
        if detected := sniff_signature(head):
            return detected
        if head.startswith(ZIP_SIGNATURE):
            stream.seek(start)
            return XLSX if _is_xlsx(stream) else None
        stream.seek(start)
        return CSV if looks_like_csv(stream.read(CSV_SAMPLE_SIZE)) else None
    finally:
        stream.seek(start)


def _is_xlsx(stream: BinaryIO) -> bool:
    """A ZIP is an XLSX only if it holds the workbook part (a .docx/.zip doesn't)."""
    try:
        with zipfile.ZipFile(stream) as archive:
            return XLSX_MARKER in archive.namelist()
    except (zipfile.BadZipFile, OSError, ValueError):
        return False


def looks_like_csv(sample: bytes) -> bool:
    """CSV has no signature: require decodable text with a consistent delimiter.

    Prose (a .txt renamed to .csv/.pdf) fails because its comma count varies per line.
    """
    text = _decode_text(sample)
    if text is None:
        return False

    lines = [line for line in text.splitlines() if line.strip()]
    if len(sample) == CSV_SAMPLE_SIZE and len(lines) > 1:
        lines = lines[:-1]  # the last line may be cut off mid-row
    if len(lines) < CSV_MIN_ROWS:
        return False

    try:
        dialect = csv.Sniffer().sniff("\n".join(lines[:50]), delimiters=CSV_DELIMITERS)
    except csv.Error:
        return False

    widths = [len(row) for row in csv.reader(lines, dialect)]
    dominant = max(set(widths), key=widths.count)
    consistent = widths.count(dominant) / len(widths)
    return dominant >= CSV_MIN_COLUMNS and consistent >= CSV_CONSISTENT_ROW_RATIO


def _decode_text(sample: bytes) -> str | None:
    """Decode a text sample, or None if it looks binary."""
    for bom, encoding in ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
        if sample.startswith(bom):
            return _try_decode(sample[len(bom) :], encoding)
    if b"\x00" in sample:
        return None  # NUL bytes without a UTF-16 BOM: binary
    text = _try_decode(sample.removeprefix(b"\xef\xbb\xbf"), "utf-8")
    if text is None:
        # Legacy 8-bit exports (Excel "CSV" on Windows). cp1252 leaves 5 bytes undefined.
        text = _try_decode(sample, "cp1252")
    if text is None:
        return None
    printable = sum(ch.isprintable() or ch in "\r\n\t" for ch in text)
    return text if printable / len(text) >= 0.95 else None


def _try_decode(data: bytes, encoding: str) -> str | None:
    # A truncated sample can end mid-character, so also try without the last 1-3 bytes.
    # (Only the tail is forgiven: an invalid byte anywhere earlier still fails.)
    for cut in range(4 if encoding.startswith("utf") else 1):
        try:
            return data[: len(data) - cut].decode(encoding)
        except UnicodeDecodeError:
            continue
    return None
