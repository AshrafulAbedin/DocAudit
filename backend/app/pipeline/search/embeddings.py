"""Text embeddings for semantic search: all-MiniLM-L6-v2 (384 dimensions, normalized), run
locally with fastembed (ONNX Runtime). No document text leaves the machine.

fastembed, not sentence-transformers: same model, but no PyTorch (several GB in the Linux
image). The model (~90 MB) is downloaded once into `embedding_cache_dir` on first use.

Chunks: page text cut into ~800-character pieces on word boundaries, overlapping by ~100,
so a phrase on a boundary is still found whole in one of them.
"""

import logging
import re
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Final, Protocol

logger = logging.getLogger(__name__)

MODEL_NAME: Final = "sentence-transformers/all-MiniLM-L6-v2"
DIMENSIONS: Final = 384
CHUNK_CHARS: Final = 800
CHUNK_OVERLAP: Final = 100
BATCH_SIZE: Final = 32


class EmbeddingUnavailableError(Exception):
    """The model can't be loaded (not downloaded and offline, broken cache...)."""


class Embedder(Protocol):
    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class FastEmbedder:
    """Loaded on first use, once per process (thread-safe); then reused."""

    def __init__(self, cache_dir: Path, model_name: str = MODEL_NAME) -> None:
        self.cache_dir = cache_dir
        self.model_name = model_name
        self._model: object | None = None
        self._lock = threading.Lock()

    def _load(self) -> object:
        with self._lock:
            if self._model is None:
                try:
                    import onnxruntime
                    from fastembed import TextEmbedding

                    # ONNX Runtime can send usage telemetry; nothing leaves this machine.
                    onnxruntime.disable_telemetry_events()

                    self.cache_dir.mkdir(parents=True, exist_ok=True)
                    self._model = TextEmbedding(self.model_name, cache_dir=str(self.cache_dir))
                except Exception as exc:
                    logger.warning(
                        "embedding model unavailable", extra={"error_type": type(exc).__name__}
                    )
                    raise EmbeddingUnavailableError(type(exc).__name__) from None
            return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._load()
        vectors = model.embed(list(texts), batch_size=BATCH_SIZE)  # type: ignore[attr-defined]
        return [[float(x) for x in vector] for vector in vectors]


_WORD = re.compile(r"\S+")


def chunk_text(text: str, size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Whitespace-normalized pieces of about `size` characters, cut between words."""
    words = _WORD.findall(text)
    chunks: list[str] = []
    start = 0
    while start < len(words):
        length, end = 0, start
        while end < len(words) and (length + len(words[end]) + 1 <= size or end == start):
            length += len(words[end]) + 1
            end += 1
        chunks.append(" ".join(words[start:end]))
        if end >= len(words):
            break
        # Step back by about `overlap` characters, always moving forward.
        back, kept = end, 0
        while back > start + 1 and kept < overlap:
            back -= 1
            kept += len(words[back]) + 1
        start = back
    return chunks
