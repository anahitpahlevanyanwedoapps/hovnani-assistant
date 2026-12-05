"""The create flow shared by the text and file endpoints:
check duplicates -> save the file -> insert the row (removing the file again if that fails).

SQLite allows one writer at a time, so no DB session is held while the file is written: one short session
for the checks, one for the insert. Logs carry ids, sizes and types only, never document text.
"""

import logging
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ingestion.api.schemas import BookMetadata, PostMetadata
from app.ingestion.models import Document, DocumentChunk, DocumentStatus, FileType
from app.ingestion.storage import Storage

log = logging.getLogger(__name__)


def ingest_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code, detail={"code": code, "message": message})


def already_exists() -> HTTPException:
    return ingest_error(
        status.HTTP_409_CONFLICT,
        "already_exists",
        "A document with this source_id already exists; updates are not supported yet",
    )


@dataclass
class NewContent:
    """What is stored: `data` (small, e.g. Markdown) or `path` (a temp file, moved into storage)."""

    file_type: FileType
    size_bytes: int
    content_hash: str
    data: bytes | None = None
    path: Path | None = None
    original_filename: str | None = None


async def _check_duplicates(session: AsyncSession, metadata: BookMetadata | PostMetadata, content_hash: str):
    """409 for the same (source_app, source_id), a document_id already in use, or the same file content."""
    document_id = metadata.document_id
    same_id = (
        await session.execute(
            select(Document.source_app, Document.source_id).where(
                or_(
                    (Document.source_app == metadata.source_app) & (Document.source_id == metadata.source_id),
                    Document.document_id == document_id,
                )
            )
        )
    ).first()
    if same_id is not None:
        if tuple(same_id) == (metadata.source_app, metadata.source_id):
            raise already_exists()
        # a different source_id that slugs to the same document_id ("Post 1" vs "post-1")
        raise ingest_error(
            status.HTTP_409_CONFLICT,
            "document_id_taken",
            f"source_id maps to document_id {document_id!r}, which another source_id already uses",
        )
    same_content = (
        await session.execute(
            select(Document.title)
            .where(Document.source_app == metadata.source_app, Document.content_hash == content_hash)
            .limit(1)
        )
    ).scalar_one_or_none()
    if same_content is not None:
        raise ingest_error(
            status.HTTP_409_CONFLICT, "duplicate_content", f"Already added as {same_content!r}"
        )


async def _insert(session: AsyncSession, document: Document) -> None:
    session.add(document)
    await session.commit()


async def create_document(
    sessions: async_sessionmaker[AsyncSession],
    storage: Storage,
    metadata: BookMetadata | PostMetadata,
    content: NewContent,
) -> Document:
    document_id = metadata.document_id
    async with sessions() as session:
        await _check_duplicates(session, metadata, content.content_hash)

    try:
        if content.path is not None:
            key = await storage.save_file(document_id, content.file_type, content.path)
        else:
            key = await storage.save_bytes(document_id, content.file_type, content.data or b"")
    except FileExistsError:
        # another request with the same document_id is being stored right now (or an orphaned file)
        log.warning("ingest: file already stored for %s", document_id)
        raise already_exists() from None

    document = Document(
        document_id=document_id,
        source_app=metadata.source_app,
        source_id=metadata.source_id,
        source=metadata.source,
        title=metadata.title,
        language=metadata.language,
        category=metadata.category,
        meta=metadata.type_specific(),
        file_path=key,
        file_type=content.file_type.value,
        original_filename=content.original_filename,
        size_bytes=content.size_bytes,
        content_hash=content.content_hash,
        status=DocumentStatus.RECEIVED.value,
    )
    try:
        async with sessions() as session:
            await _insert(session, document)
    except BaseException as exc:
        # never leave a file without its row
        await storage.delete(document_id)
        if isinstance(exc, IntegrityError):
            log.info("ingest: duplicate on insert for %s", document_id)
            raise already_exists() from None
        log.exception("ingest: insert failed for %s; stored file removed", document_id)
        raise

    log.info(
        "ingest: received %s (app=%s source=%s type=%s size=%d)",
        document_id,
        metadata.source_app,
        metadata.source,
        content.file_type.value,
        content.size_bytes,
    )
    return document


async def get_document(session: AsyncSession, source_app: str, source_id: str) -> Document | None:
    return (
        await session.execute(
            select(Document).where(Document.source_app == source_app, Document.source_id == source_id)
        )
    ).scalar_one_or_none()


async def count_chunks(session: AsyncSession, document: Document) -> int:
    return (
        await session.execute(select(func.count()).where(DocumentChunk.document_pk == document.id))
    ).scalar_one()


async def list_chunks(session: AsyncSession, document: Document) -> list[DocumentChunk]:
    rows = await session.execute(
        select(DocumentChunk)
        .where(DocumentChunk.document_pk == document.id)
        .order_by(DocumentChunk.chunk_index)
    )
    return list(rows.scalars())
