"""Prompt versioning (AGENTS.md rule 4): every prompt file's sha256 is recorded in code
(`RECORDED_SHA256`) and in docs/PROMPTS.md, so an edit without a version bump fails here."""

import re
from importlib import resources
from pathlib import Path

import pytest

from app.pipeline.extract import prompts
from app.pipeline.extract.invoice import PROMPT
from app.pipeline.extract.prompts import RECORDED_SHA256, load_prompt

BUMP = "Prompts are never edited once used: add a new version file and a new entry instead."

PROMPTS_DOC = Path(__file__).resolve().parents[3] / "docs" / "PROMPTS.md"
PROMPT_FILE = re.compile(r"^(?P<name>[a-z0-9_]+)_v(?P<version>\d+)\.md$")

PROMPT_FILES = sorted(
    entry.name for entry in resources.files(prompts).iterdir() if entry.name.endswith(".md")
)


def test_prompt_files_exist() -> None:
    assert "extract_invoice_v1.md" in PROMPT_FILES


@pytest.mark.parametrize("filename", PROMPT_FILES)
def test_prompt_file_is_versioned_and_recorded(filename: str) -> None:
    match = PROMPT_FILE.match(filename)
    assert match, f"{filename}: prompt files are named <name>_v<N>.md"
    prompt = load_prompt(match["name"], int(match["version"]))

    assert prompt.id in RECORDED_SHA256, f"{prompt.id}: add its sha256 to RECORDED_SHA256"
    assert RECORDED_SHA256[prompt.id] == prompt.sha256, f"{filename} changed. {BUMP}"


@pytest.mark.parametrize("filename", PROMPT_FILES)
def test_prompt_file_is_documented(filename: str) -> None:
    if not PROMPTS_DOC.is_file():  # docs aren't part of every checkout (Markdown is ignored)
        pytest.skip("docs/PROMPTS.md not present")
    prompt_id = filename.removesuffix(".md")
    recorded = re.search(
        rf"File: `{re.escape(filename)}`\s*\n- sha256: `(?P<sha>[0-9a-f]{{64}})`",
        PROMPTS_DOC.read_text(encoding="utf-8"),
    )
    assert recorded, f"{filename} has no entry (File + sha256 lines) in docs/PROMPTS.md"
    assert recorded["sha"] == RECORDED_SHA256.get(prompt_id), f"docs/PROMPTS.md is stale. {BUMP}"


def test_prompt_text_is_machine_independent() -> None:
    text = PROMPT.text
    assert "\r" not in text  # CRLF checkouts hash and cache the same as LF ones
    assert text.endswith("\n") and not text.endswith("\n\n")
    assert text == text.lstrip()


def test_invoice_extraction_uses_v1() -> None:
    assert PROMPT.id == "extract_invoice_v1"
    assert load_prompt("extract_invoice", 1) is PROMPT  # loaded once


def test_unknown_prompt_version_fails() -> None:
    with pytest.raises(FileNotFoundError):
        load_prompt("extract_invoice", 999)
