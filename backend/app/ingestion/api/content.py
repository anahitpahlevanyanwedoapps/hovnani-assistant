"""From request content to the stored file: text -> Markdown, uploads -> checked PDF/DOCX/XLSX."""

import hashlib
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Literal

from markitdown.converters import HtmlConverter

from app.ingestion.models import FileType

TextFormat = Literal["text", "markdown", "html"]

CHUNK = 1024 * 1024
# a zip with one of these files inside is a real DOCX / XLSX
_ZIP_MARKER = {FileType.DOCX: "word/document.xml", FileType.XLSX: "xl/workbook.xml"}
_OLD_OFFICE = {".doc": ".docx", ".xls": ".xlsx"}
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # the old binary .doc / .xls format
EXTENSIONS = {".pdf": FileType.PDF, ".docx": FileType.DOCX, ".xlsx": FileType.XLSX}


class UnsupportedFile(ValueError):
    """415: the message is safe to show to the caller."""


class FileTooLarge(ValueError):
    """413."""


def to_markdown(content: str, fmt: TextFormat) -> str:
    """html -> Markdown with markitdown (scripts and styles dropped); text and markdown unchanged.
    Uses markitdown's HTML converter directly, so no file-type detection model is loaded."""
    if fmt == "html":
        return HtmlConverter().convert_string(content).markdown
    return content


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_type_from_name(filename: str | None) -> FileType:
    """From the extension alone; 415 for anything but .pdf / .docx / .xlsx."""
    suffix = Path(filename or "").suffix.lower()
    if suffix in _OLD_OFFICE:
        raise UnsupportedFile(
            f"{suffix} (old Word/Excel format) is not supported: "
            f"save it as {_OLD_OFFICE[suffix]} and send again"
        )
    if suffix not in EXTENSIONS:
        raise UnsupportedFile("Only PDF, DOCX and XLSX files are accepted")
    return EXTENSIONS[suffix]


@dataclass
class SpooledUpload:
    path: Path
    size_bytes: int
    content_hash: str


def spool_upload(src: BinaryIO, max_bytes: int) -> SpooledUpload:
    """Copy an upload to our own temp file in chunks, hashing it, never more than max_bytes (+1) read.
    Blocking: run it in a thread. The caller owns (and deletes) the returned file."""
    digest = hashlib.sha256()
    size = 0
    tmp = tempfile.NamedTemporaryFile(prefix="ingest-", suffix=".upload", delete=False)  # noqa: SIM115
    path = Path(tmp.name)
    try:
        with tmp:
            while chunk := src.read(CHUNK):
                size += len(chunk)
                if size > max_bytes:
                    raise FileTooLarge
                digest.update(chunk)
                tmp.write(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return SpooledUpload(path=path, size_bytes=size, content_hash=digest.hexdigest())


def check_magic(path: Path, file_type: FileType) -> None:
    """The bytes must match the extension (blocking: run it in a thread)."""
    with path.open("rb") as f:
        head = f.read(8)
    ext = f".{file_type.value}"
    if head.startswith(_OLE_MAGIC):
        raise UnsupportedFile(
            f"This is an old Word/Excel file (.doc/.xls) named {ext}: save it as {ext} and send again"
        )
    if file_type is FileType.PDF:
        if not head.startswith(b"%PDF"):
            raise UnsupportedFile("The file content is not a PDF (it does not start with %PDF)")
        return
    marker = _ZIP_MARKER[file_type]
    # reads only the zip's table of contents; nothing is extracted
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
    except zipfile.BadZipFile:
        raise UnsupportedFile(f"The file content is not a valid {ext} file") from None
    if marker not in names:
        raise UnsupportedFile(f"The file content does not match its {ext} extension")
