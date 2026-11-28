"""Reciprocal Rank Fusion (Cormack et al., 2009): merge ranked lists without comparing
their scores (a ts_rank and a cosine similarity are not on the same scale).

    score(item) = sum over lists of 1 / (k + rank)        rank is 1-based, k = 60
"""

from collections.abc import Hashable, Sequence
from typing import Final

RRF_K: Final = 60


def reciprocal_rank_fusion[K: Hashable](
    rankings: Sequence[Sequence[K]], k: int = RRF_K
) -> list[tuple[K, float]]:
    """Items of all rankings by fused score, best first (ties: first seen first)."""
    scores: dict[K, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    order = {item: i for i, item in enumerate(scores)}
    return sorted(scores.items(), key=lambda pair: (-pair[1], order[pair[0]]))
