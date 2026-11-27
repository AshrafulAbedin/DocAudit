import hashlib
import io
import re
from pathlib import Path

import pytest

from app.services.storage import CHUNK_SIZE, FileTooLargeError, LocalStorage, new_storage_key


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path / "storage")


def test_key_is_random_and_sharded() -> None:
    key = new_storage_key("pdf")

    assert re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{32}\.pdf", key)
    assert key[:2] == key.split("/")[2][:2] and key[3:5] == key.split("/")[2][2:4]
    assert new_storage_key("pdf") != key


def test_save_streams_and_hashes(storage: LocalStorage) -> None:
    data = b"x" * (CHUNK_SIZE * 2 + 123)  # several chunks

    stored = storage.save(io.BytesIO(data), extension="pdf", max_bytes=len(data))

    assert stored.size_bytes == len(data)
    assert stored.sha256 == hashlib.sha256(data).hexdigest()
    assert stored.key.endswith(".pdf")
    with storage.open(stored.key) as f:
        assert f.read() == data


def test_too_large_leaves_nothing_behind(storage: LocalStorage) -> None:
    with pytest.raises(FileTooLargeError):
        storage.save(io.BytesIO(b"x" * 101), extension="pdf", max_bytes=100)

    assert [p for p in storage.root.rglob("*") if p.is_file()] == []


def test_exactly_max_bytes_is_allowed(storage: LocalStorage) -> None:
    stored = storage.save(io.BytesIO(b"x" * 100), extension="csv", max_bytes=100)

    assert stored.size_bytes == 100


def test_delete_is_idempotent(storage: LocalStorage) -> None:
    stored = storage.save(io.BytesIO(b"abc"), extension="csv", max_bytes=10)

    storage.delete(stored.key)
    storage.delete(stored.key)

    assert not storage.exists(stored.key)


@pytest.mark.parametrize("key", ["../outside.pdf", "ab/../../outside.pdf", "/etc/passwd"])
def test_keys_cannot_escape_the_root(storage: LocalStorage, key: str) -> None:
    with pytest.raises(ValueError, match="escapes"):
        storage.path_for(key)
