"""Chunking, Reciprocal Rank Fusion and headline parsing (pure)."""

import itertools

import pytest

from app.pipeline.search.embeddings import chunk_text
from app.pipeline.search.hybrid import reciprocal_rank_fusion
from app.services.search import parse_headline


def test_short_text_is_one_chunk_with_spaces_normalized() -> None:
    assert chunk_text("ACME   Supplies\n\nInvoice  No: 42") == ["ACME Supplies Invoice No: 42"]


def test_empty_text_has_no_chunks() -> None:
    assert chunk_text("") == [] and chunk_text("  \n\t ") == []


def test_long_text_is_cut_between_words_with_overlap() -> None:
    words = [f"word{i:03d}" for i in range(400)]  # 8 chars each
    chunks = chunk_text(" ".join(words), size=200, overlap=40)

    assert all(len(c) <= 200 for c in chunks)
    assert " ".join(words).startswith(chunks[0])
    for left, right in itertools.pairwise(chunks):
        assert set(left.split()[-4:]) & set(right.split()[:6])  # overlap
    assert chunks[-1].split()[-1] == "word399"  # nothing lost at the end
    found = {w for c in chunks for w in c.split()}
    assert found == set(words)


def test_a_word_longer_than_a_chunk_still_makes_progress() -> None:
    chunks = chunk_text("x" * 50 + " tail", size=20, overlap=5)
    assert chunks == ["x" * 50, "tail"]


def test_rrf_rewards_agreement() -> None:
    fused = reciprocal_rank_fusion([["a", "b", "c"], ["b", "c", "d"]])
    assert [item for item, _ in fused] == ["b", "c", "a", "d"]
    assert fused[0][1] == pytest.approx(1 / 62 + 1 / 61)


def test_rrf_single_list_keeps_order_and_ties_keep_first_seen() -> None:
    assert [i for i, _ in reciprocal_rank_fusion([["x", "y"]])] == ["x", "y"]
    assert [i for i, _ in reciprocal_rank_fusion([["p"], ["q"]])] == ["p", "q"]


def test_parse_headline() -> None:
    text, spans = parse_headline("Total \x02due\x03: 1,150.00 \x02USD\x03")
    assert text == "Total due: 1,150.00 USD"
    assert [text[a:b] for a, b in spans] == ["due", "USD"]
    assert parse_headline("") == ("", [])
