"""CSV files: encoding and delimiter detection, every cell kept as text.

Encoding, in order:
  1. a byte-order mark (UTF-8 / UTF-16);
  2. strict UTF-8 over the whole file;
  3. charset-normalizer, but only when its answer decodes to mostly *non-Latin* letters
     (Cyrillic, Greek, Arabic...): measured on short Latin-script exports it confused
     cp1252 / cp1250 / latin-1 / mac_latin2 and garbled them ("€" -> "Ź");
  4. the configured fallback (`CSV_FALLBACK_ENCODING`, default cp1252: Excel on Western
     European Windows).
Undecodable bytes become U+FFFD and are counted, never guessed.

Delimiter: an Excel `sep=;` first line wins; otherwise the candidate that splits the most
rows into the same number of columns (csv.Sniffer's pick breaks ties). European exports like
`1.150,00;INV-1` make the comma look plausible, but only ";" gives consistent columns.
"""

import codecs
import csv
import re
import unicodedata
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import TextIO

import charset_normalizer

from app.pipeline.ingest.errors import CorruptedFileError
from app.pipeline.ingest.table import CellBudget, Sheet, trimmed

DELIMITERS = ",;\t|"
SAMPLE_CHARS = 64 * 1024
SNIFF_LINES = 100
DETECT_BYTES = 1024 * 1024  # charset-normalizer looks at the start of the file only
_SEP_LINE = re.compile(r"sep=(.)", re.IGNORECASE)


class CsvFile:
    sheet_count = 1

    def __init__(self, path: Path, *, fallback_encoding: str = "cp1252") -> None:
        self.path = path
        self.encoding, self.encoding_source = detect_encoding(path, fallback_encoding)
        with self._open() as source:
            sample = source.read(SAMPLE_CHARS)
        if not sample.strip():
            raise CorruptedFileError("The CSV file has no content")
        self.delimiter, self._skip_sep_line = sniff_delimiter(
            sample, truncated=len(sample) == SAMPLE_CHARS
        )

    def close(self) -> None:
        pass  # the file is only open while reading

    def sheets(self) -> Iterator[Sheet]:
        yield self._read()

    def _read(self) -> Sheet:
        budget = CellBudget()
        rows = []
        replaced = 0
        with self._open() as source:
            if self._skip_sep_line:
                source.readline()
            reader = csv.reader(source, delimiter=self.delimiter, quotechar='"', strict=False)
            try:
                for row_no, cells in enumerate(reader, start=1):
                    texts = trimmed(cells)
                    budget.row(scanned=len(cells), kept=sum(bool(t.strip()) for t in texts))
                    replaced += sum(t.count("�") for t in texts)
                    if any(t.strip() for t in texts):
                        rows.append((row_no, texts))
            except csv.Error:  # e.g. a field over csv.field_size_limit (128 KB)
                raise CorruptedFileError("The CSV file could not be parsed") from None
        info: dict[str, object] = {
            "encoding": self.encoding,
            "encoding_source": self.encoding_source,
            "delimiter": self.delimiter,
        }
        if replaced:
            info["undecodable_chars"] = replaced
        return Sheet(name=None, rows=rows, info=info)

    def _open(self) -> TextIO:
        # newline="": the csv module handles line breaks itself (quoted fields may hold them).
        return self.path.open(encoding=self.encoding, errors="replace", newline="")


def detect_encoding(path: Path, fallback: str) -> tuple[str, str]:
    """(encoding, how it was decided): "bom", "utf-8", "detected" or "fallback"."""
    with path.open("rb") as source:
        head = source.read(DETECT_BYTES)
    if head.startswith(codecs.BOM_UTF8):
        return "utf-8-sig", "bom"
    if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16", "bom"
    if is_utf8(path):
        return "utf-8", "utf-8"
    best = charset_normalizer.from_bytes(head).best()
    if best is not None and mostly_non_latin(str(best)):
        return codecs.lookup(best.encoding).name, "detected"
    return fallback, "fallback"


def is_utf8(path: Path) -> bool:
    """Strict UTF-8 check over the whole file, streamed (an invalid byte at the end counts)."""
    decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
    try:
        with path.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                decoder.decode(chunk)
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        return False
    return True


def mostly_non_latin(text: str) -> bool:
    """Do the non-ASCII letters belong mostly to a non-Latin script?"""
    letters = [ch for ch in text if ord(ch) > 127 and ch.isalpha()]
    if not letters:
        return False
    non_latin = sum(not unicodedata.name(ch, "").startswith("LATIN") for ch in letters)
    return non_latin / len(letters) > 0.5


def sniff_delimiter(sample: str, *, truncated: bool = False) -> tuple[str, bool]:
    """(delimiter, whether the first line is an Excel `sep=` hint to skip)."""
    lines = [line for line in sample.splitlines() if line.strip()]
    if lines and (hint := _SEP_LINE.fullmatch(lines[0].strip())):
        return hint.group(1), True
    if truncated and len(lines) > 1:
        lines = lines[:-1]  # cut off mid-row
    lines = lines[:SNIFF_LINES]
    try:
        sniffed: str | None = csv.Sniffer().sniff("\n".join(lines), delimiters=DELIMITERS).delimiter
    except csv.Error:
        sniffed = None
    return max(DELIMITERS, key=lambda d: (*_consistency(lines, d), d == sniffed)), False


def _consistency(lines: list[str], delimiter: str) -> tuple[bool, float, int]:
    """(splits into 2+ columns, share of rows with the usual column count, that count)."""
    widths = [len(row) for row in csv.reader(lines, delimiter=delimiter)]
    if not widths:
        return False, 0.0, 0
    usual, count = Counter(widths).most_common(1)[0]
    return usual >= 2, round(count / len(widths), 2), usual
