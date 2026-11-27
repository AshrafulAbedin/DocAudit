"""Text clean-up: representation only, never the visible content."""

import pytest

from app.pipeline.ingest.text import clean_text, unreadable_char_ratio, usable_char_count


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Total\r\nDue", "Total\nDue"),
        ("Total\rDue", "Total\nDue"),
        ("Tot\x00al", "Total"),  # NUL can't be stored in Postgres text
        ("A\x02B\x1bC\x7fD\x85E", "ABCDE"),  # other control characters
        ("﻿Invoice￾", "Invoice"),  # BOM / PDF engine markers
        ("Line   \nNext\t\t", "Line\nNext"),  # trailing whitespace
        ("a\n\n\n\n\nb", "a\n\nb"),  # runs of blank lines
        ("  \n Invoice \n  ", "Invoice"),
        ("Café", "Café"),  # NFC: combining accent joined
        ("Col1\tCol2", "Col1\tCol2"),  # tabs inside a line kept
        ("1,234.50 €  ", "1,234.50 €"),  # values untouched
        ("ﬁnance", "ﬁnance"),  # ligature kept (NFC, not NFKC)
        ("", ""),
    ],
)
def test_clean_text(raw: str, expected: str) -> None:
    assert clean_text(raw) == expected


def test_usable_char_count_ignores_punctuation_and_space() -> None:
    assert usable_char_count("A-1, b 2.  ---|") == 4


@pytest.mark.parametrize(
    ("text", "ratio"),
    [("", 0.0), ("   ", 0.0), ("abcd", 0.0), ("ab��", 0.5), ("a ", 0.5)],
)
def test_unreadable_char_ratio(text: str, ratio: float) -> None:
    assert unreadable_char_ratio(text) == ratio
