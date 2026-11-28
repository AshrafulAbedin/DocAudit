"""Versioned prompts (AGENTS.md rule 4). Each prompt is a file `<name>_v<N>.md` in this
folder, used as-is as the system prompt. A prompt file is never edited once used: a change
is a new file with the next version, its hash in `RECORDED_SHA256`, and an entry in
docs/PROMPTS.md. tests/unit/test_prompts.py checks the hashes, so an edit without a version
bump fails CI.
"""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from typing import Final

# sha256 of each released prompt's text (as `load_prompt` returns it). Never change an
# entry: add a new version instead.
RECORDED_SHA256: Final[Mapping[str, str]] = {
    "extract_invoice_v1": "3e3dd160af6f246da554356c5a4d4a0d8ce603bcaf5b7d9166597bb3563c9f37",
    "classify_page_v1": "ef6f5bb847c78df52e3207a75f0dd4ca8bf0d80f1da88ef6d5cd5c534e9edd8f",
    "map_columns_v1": "a634b19e79797b043934bfdfa3a222bb06c4083374549f59ace879cfb6fe28ac",
}


@dataclass(frozen=True, slots=True)
class Prompt:
    name: str  # e.g. "extract_invoice"
    version: int
    text: str

    @property
    def id(self) -> str:
        """Stored on every invoice as `prompt_version`, e.g. "extract_invoice_v1"."""
        return f"{self.name}_v{self.version}"

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


@lru_cache
def load_prompt(name: str, version: int) -> Prompt:
    raw = resources.files(__package__).joinpath(f"{name}_v{version}.md").read_text("utf-8")
    # Same bytes on every checkout (git may convert to CRLF on Windows): the hash, and the
    # API's prompt cache, must not depend on the machine.
    text = raw.replace("\r\n", "\n").strip() + "\n"
    return Prompt(name=name, version=version, text=text)
