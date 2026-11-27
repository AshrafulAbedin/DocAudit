"""Text clean-up shared by the ingesters.

Only changes representation (line endings, invisible control characters, Unicode form),
never the visible content: extracted values must stay exactly as the source has them.
"""

import re
import unicodedata

# C0/C1 control characters except tab and newline, plus BOM and the non-characters PDF
# engines use as markers. NUL in particular can't be stored in a Postgres `text` column.
_INVISIBLE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f﻿￾￿]")
_TRAILING_SPACE = re.compile(r"[ \t]+$", re.MULTILINE)
_MANY_BLANK_LINES = re.compile(r"\n{3,}")


def clean_text(raw: str) -> str:
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = _INVISIBLE.sub("", text)
    text = unicodedata.normalize("NFC", text)
    text = _TRAILING_SPACE.sub("", text)
    text = _MANY_BLANK_LINES.sub("\n\n", text)
    return text.strip()


def usable_char_count(text: str) -> int:
    """Letters and digits: what makes text worth keeping (punctuation and rules don't)."""
    return sum(ch.isalnum() for ch in text)


def unreadable_char_ratio(text: str) -> float:
    """Share of visible characters that are U+FFFD or private-use: signs of a font without
    a Unicode mapping, where the text layer is garbage even though it is long."""
    visible = [ch for ch in text if not ch.isspace()]
    if not visible:
        return 0.0
    bad = sum(ch == "�" or unicodedata.category(ch) == "Co" for ch in visible)
    return bad / len(visible)
