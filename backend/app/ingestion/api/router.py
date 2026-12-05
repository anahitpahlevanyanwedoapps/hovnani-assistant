"""Ingestion API: content apps add documents. Mounted under /api by app.main. No authentication yet.

Nothing is processed here: the content is stored as a file, a `documents` row is saved with status
"received", and the answer is 202. See docs/ingestion.md.
"""

import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, Request, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.datastructures import UploadFile

from app.core.db import get_async_session, get_session_maker
from app.core.settings import get_settings
from app.ingestion.api import content as c
from app.ingestion.api.schemas import (
    ChunkOut,
    DocumentAccepted,
    DocumentChunksOut,
    DocumentStatusOut,
    PostMetadata,
    TextDocumentIn,
    metadata_adapter,
)
from app.ingestion.api.service import (
    NewContent,
    count_chunks,
    create_document,
    get_document,
    ingest_error,
    list_chunks,
)
from app.ingestion.models import FileType
from app.ingestion.storage import Storage, get_storage

router = APIRouter(prefix="/ingest", tags=["ingestion"])

# room for the multipart boundaries and the metadata field on top of the file itself
MULTIPART_OVERHEAD_BYTES = 256 * 1024
MAX_METADATA_BYTES = 64 * 1024

_ERRORS = {
    status.HTTP_409_CONFLICT: {"description": "already_exists | document_id_taken | duplicate_content"},
    status.HTTP_413_CONTENT_TOO_LARGE: {"description": "too_large"},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {"description": "invalid metadata or content"},
}


def _validation_error(
    loc: tuple, msg: str, type_: str = "value_error", input_=None
) -> RequestValidationError:
    return RequestValidationError([{"type": type_, "loc": loc, "msg": msg, "input": input_}])


@router.post(
    "/documents/text",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=DocumentAccepted,
    responses=_ERRORS,
)
async def add_text_document(
    body: TextDocumentIn,
    sessions: async_sessionmaker[AsyncSession] = Depends(get_session_maker),
    storage: Storage = Depends(get_storage),
):
    """A post as text (plain, Markdown or HTML), stored as <document_id>/original.md."""
    metadata = body.metadata
    if not isinstance(metadata, PostMetadata):
        raise _validation_error(
            ("body", "metadata", "source"),
            'The text endpoint accepts posts only (source "post"); send books to /api/ingest/documents/file',
            input_=metadata.source,
        )
    max_chars = get_settings().ingest_max_text_chars
    if len(body.content) > max_chars:
        raise ingest_error(
            status.HTTP_413_CONTENT_TOO_LARGE, "too_large", f"content is longer than {max_chars} characters"
        )
    markdown = (await asyncio.to_thread(c.to_markdown, body.content, body.format)).strip()
    if not markdown:
        raise _validation_error(("body", "content"), "content is empty (after conversion to Markdown)")
    data = (markdown + "\n").encode("utf-8")
    document = await create_document(
        sessions,
        storage,
        metadata,
        NewContent(file_type=FileType.MD, size_bytes=len(data), content_hash=c.sha256_hex(data), data=data),
    )
    return DocumentAccepted(document_id=document.document_id, status=document.status)


_MULTIPART_SCHEMA = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["metadata", "file"],
                    "properties": {
                        "metadata": {
                            "type": "string",
                            "description": "Book or post metadata as a JSON string",
                        },
                        "file": {"type": "string", "format": "binary", "description": "PDF, DOCX or XLSX"},
                    },
                }
            }
        },
    }
}


def _safe_filename(name: str | None) -> str | None:
    """Only the base name, at most 255 chars (never used as a path)."""
    if not name:
        return None
    base = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    return base[:255] or None


@router.post(
    "/documents/file",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=DocumentAccepted,
    responses={
        **_ERRORS,
        status.HTTP_411_LENGTH_REQUIRED: {"description": "length_required"},
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: {"description": "unsupported_file_type"},
    },
    openapi_extra=_MULTIPART_SCHEMA,
)
async def add_file_document(
    request: Request,
    sessions: async_sessionmaker[AsyncSession] = Depends(get_session_maker),
    storage: Storage = Depends(get_storage),
):
    """A book or post as a PDF, DOCX or XLSX file (multipart: `metadata` JSON string + `file`).

    The request is parsed here (not by FastAPI) so an oversized upload is refused from its Content-Length
    before anything is read, and the file is copied to a temp file in chunks with a hard size cap.
    """
    max_mb = get_settings().ingest_max_file_mb
    max_bytes = max_mb * 1024 * 1024
    too_large = ingest_error(
        status.HTTP_413_CONTENT_TOO_LARGE, "too_large", f"The file is larger than {max_mb} MB"
    )
    length = request.headers.get("content-length", "")
    if not length.isdigit():
        raise ingest_error(
            status.HTTP_411_LENGTH_REQUIRED, "length_required", "Content-Length header is required"
        )
    if int(length) > max_bytes + MULTIPART_OVERHEAD_BYTES:
        raise too_large

    async with request.form(max_files=1, max_fields=1, max_part_size=MAX_METADATA_BYTES) as form:
        raw_metadata = form.get("metadata")
        upload = form.get("file")
        if not isinstance(raw_metadata, str):
            raise _validation_error(("body", "metadata"), "Field required", "missing")
        if not isinstance(upload, UploadFile):
            raise _validation_error(("body", "file"), "Field required", "missing")
        try:
            metadata = metadata_adapter.validate_json(raw_metadata)
        except ValidationError as exc:
            raise RequestValidationError(
                [{**e, "loc": ("body", "metadata", *e["loc"])} for e in exc.errors(include_url=False)]
            ) from None

        try:
            file_type = c.file_type_from_name(upload.filename)
            spooled = await asyncio.to_thread(c.spool_upload, upload.file, max_bytes)
        except c.UnsupportedFile as exc:
            raise ingest_error(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "unsupported_file_type", str(exc)
            ) from None
        except c.FileTooLarge:
            raise too_large from None

    tmp: Path = spooled.path
    try:
        if spooled.size_bytes == 0:
            raise _validation_error(("body", "file"), "The file is empty")
        try:
            await asyncio.to_thread(c.check_magic, tmp, file_type)
        except c.UnsupportedFile as exc:
            raise ingest_error(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "unsupported_file_type", str(exc)
            ) from None
        document = await create_document(
            sessions,
            storage,
            metadata,
            NewContent(
                file_type=file_type,
                size_bytes=spooled.size_bytes,
                content_hash=spooled.content_hash,
                path=tmp,
                original_filename=_safe_filename(upload.filename),
            ),
        )
    finally:
        await asyncio.to_thread(tmp.unlink, missing_ok=True)  # already moved into storage on success
    return DocumentAccepted(document_id=document.document_id, status=document.status)


def _not_found():
    return ingest_error(status.HTTP_404_NOT_FOUND, "not_found", "No such document")


# registered BEFORE the status route: {source_id:path} would otherwise swallow the "/chunks" suffix
@router.get("/documents/{source_app}/{source_id:path}/chunks", response_model=DocumentChunksOut)
async def get_document_chunks(
    source_app: str, source_id: str, session: AsyncSession = Depends(get_async_session)
):
    """The chunks the pipeline made from a document (empty until it is processed), to review them."""
    document = await get_document(session, source_app, source_id)
    if document is None:
        raise _not_found()
    chunks = await list_chunks(session, document)
    return DocumentChunksOut(
        document_id=document.document_id,
        status=document.status,
        chunks=[ChunkOut.model_validate(c) for c in chunks],
    )


@router.get("/documents/{source_app}/{source_id:path}", response_model=DocumentStatusOut)
async def get_document_status(
    source_app: str, source_id: str, session: AsyncSession = Depends(get_async_session)
):
    """Status of one document, looked up by the app's own source_id. 404 if there is none."""
    document = await get_document(session, source_app, source_id)
    if document is None:
        raise _not_found()
    out = DocumentStatusOut.model_validate(document)
    out.chunk_count = await count_chunks(session, document)
    return out
