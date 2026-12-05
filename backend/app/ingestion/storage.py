"""Where original files are kept. `Storage` is the interface; `LocalStorage` is the only provider for now
(an S3 provider can implement the same methods later, with the same keys).

Key layout (provider-independent, stored in documents.file_path): "<document_id>/original.<ext>".
"""

import asyncio
import os
import re
import shutil
import tempfile
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from functools import cache
from pathlib import Path
from typing import Protocol

from app.core.settings import get_settings
from app.ingestion.models import FileType

_DOCUMENT_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,119}$")


def _check_document_id(document_id: str) -> None:
    if not _DOCUMENT_ID.match(document_id):
        raise ValueError("invalid document_id for storage")


def storage_key(document_id: str, file_type: FileType) -> str:
    _check_document_id(document_id)
    return f"{document_id}/original.{FileType(file_type).value}"


class Storage(Protocol):
    async def save_bytes(self, document_id: str, file_type: FileType, data: bytes) -> str:
        """Store `data`; returns the storage key. FileExistsError if the document already has a file."""
        ...

    async def save_file(self, document_id: str, file_type: FileType, src: Path) -> str:
        """Store a local temp file (it is moved away); returns the storage key."""
        ...

    async def delete(self, document_id: str) -> None:
        """Remove everything stored for this document. No error if nothing is there."""
        ...

    def local_path(self, key: str) -> AbstractAsyncContextManager[Path]:
        """`async with storage.local_path(key) as path:` a local file to read (an S3 provider would download
        it to a temp file and remove it afterwards). FileNotFoundError if the key is not stored."""
        ...


class LocalStorage:
    """Files under a local directory: <root>/<document_id>/original.<ext>."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()

    def path_of(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("storage key outside the storage root")
        return path

    @asynccontextmanager
    async def local_path(self, key: str) -> AsyncIterator[Path]:
        path = self.path_of(key)
        if not await asyncio.to_thread(path.is_file):
            raise FileNotFoundError(f"not stored: {key}")
        yield path  # the stored file itself: read it, never change or delete it

    async def save_bytes(self, document_id: str, file_type: FileType, data: bytes) -> str:
        key = storage_key(document_id, file_type)
        await asyncio.to_thread(self._write_bytes, self.root / key, data)
        return key

    async def save_file(self, document_id: str, file_type: FileType, src: Path) -> str:
        key = storage_key(document_id, file_type)
        await asyncio.to_thread(self._move_file, self.root / key, Path(src))
        return key

    async def delete(self, document_id: str) -> None:
        _check_document_id(document_id)
        await asyncio.to_thread(shutil.rmtree, self.root / document_id, True)

    @staticmethod
    def _prepare(target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise FileExistsError(f"already stored: {target.parent.name}")

    def _write_bytes(self, target: Path, data: bytes) -> None:
        self._prepare(target)
        # write to a temp file in the same folder, then rename: never a half-written original
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".upload-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, target)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def _move_file(self, target: Path, src: Path) -> None:
        self._prepare(target)
        tmp = target.with_name(f".upload-{target.name}")
        try:
            shutil.move(src, tmp)  # a rename on the same disk, otherwise a copy
            os.replace(tmp, target)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise


@cache
def _local_storage(root: str) -> LocalStorage:
    return LocalStorage(Path(root))


def get_storage() -> Storage:
    """FastAPI dependency (tests override it with a LocalStorage on a temp dir)."""
    return _local_storage(str(get_settings().ingest_storage_dir))
