"""File storage. Local disk now; the same interface can be backed by S3/MinIO later.

Keys are random (`ab/cd/abcd1234...ef.pdf`), never the user's filename, so a hostile name
can't traverse paths or collide, and files are spread over 65,536 folders.
"""

import hashlib
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

CHUNK_SIZE = 1024 * 1024


class FileTooLargeError(Exception):
    def __init__(self, max_bytes: int) -> None:
        super().__init__(f"file exceeds {max_bytes} bytes")
        self.max_bytes = max_bytes


@dataclass(frozen=True, slots=True)
class StoredFile:
    key: str
    sha256: str
    size_bytes: int


def new_storage_key(extension: str) -> str:
    name = uuid.uuid4().hex
    return f"{name[:2]}/{name[2:4]}/{name}.{extension}"


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def save(self, source: BinaryIO, *, extension: str, max_bytes: int) -> StoredFile:
        """Stream `source` to a new key in chunks, hashing as it goes.

        Writes to `<key>.part` then renames, so a crash or a size violation never leaves a
        half-written file under a real key.
        """
        key = new_storage_key(extension)
        final_path = self.path_for(key)
        final_path.parent.mkdir(parents=True, exist_ok=True)
        part_path = final_path.with_name(final_path.name + ".part")

        digest = hashlib.sha256()
        size = 0
        try:
            with part_path.open("xb") as out:
                while chunk := source.read(CHUNK_SIZE):
                    size += len(chunk)
                    if size > max_bytes:
                        raise FileTooLargeError(max_bytes)
                    digest.update(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            part_path.replace(final_path)
        except BaseException:
            part_path.unlink(missing_ok=True)
            raise
        return StoredFile(key=key, sha256=digest.hexdigest(), size_bytes=size)

    def path_for(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("storage key escapes the storage root")
        return path

    def open(self, key: str) -> BinaryIO:
        return self.path_for(key).open("rb")

    def exists(self, key: str) -> bool:
        return self.path_for(key).is_file()

    def delete(self, key: str) -> None:
        self.path_for(key).unlink(missing_ok=True)
