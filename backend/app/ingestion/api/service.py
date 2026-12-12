"""What the ingestion endpoints do: create, replace, change metadata, delete, archive and restore.

SQLite allows one writer at a time, so no DB session is held while a file is written: short sessions before
and after. A change is a conditional UPDATE (`status` not owned by the worker, `version` as read), so the API
and the worker never overwrite each other: a document the worker is processing or uploading answers 409 busy.
Chunk files that must leave the Knowledge Base go to kb_deletions (removed by the worker). Logs carry ids,
sizes and types only, never document text.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ingestion.api.schemas import BookMetadata, LabelCorrection, PostMetadata, Result, metadata_adapter
from app.ingestion.kb_deletions import queue_kb_deletions
from app.ingestion.models import BUSY_STATUSES, Document, DocumentChunk, DocumentStatus, FileType
from app.ingestion.storage import Storage

log = logging.getLogger(__name__)

Metadata = BookMetadata | PostMetadata
# fields that identify a document: a metadata change can't touch them
IDENTITY_FIELDS = ("source_app", "source_id", "source")


def ingest_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code, detail={"code": code, "message": message})


def already_exists() -> HTTPException:
    return ingest_error(
        status.HTTP_409_CONFLICT,
        "already_exists",
        "A document with this source_id already exists with other content or metadata; "
        "send it with PUT to replace it",
    )


def not_found() -> HTTPException:
    return ingest_error(status.HTTP_404_NOT_FOUND, "not_found", "No such document")


def busy() -> HTTPException:
    return ingest_error(
        status.HTTP_409_CONFLICT,
        "busy",
        "The document is being processed or changed right now; try again in a minute",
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


@dataclass
class Outcome:
    document_id: str
    status: str
    version: int
    result: Result


def _outcome(document: Document, result: Result) -> Outcome:
    return Outcome(document.document_id, document.status, document.version, result)


def _metadata_columns(metadata: Metadata) -> dict[str, Any]:
    return {
        "source": metadata.source,
        "title": metadata.title,
        "language": metadata.language,
        "category": metadata.category,
        "meta": metadata.type_specific(),
    }


def same_metadata(document: Document, metadata: Metadata) -> bool:
    current = {
        "source": document.source,
        "title": document.title,
        "language": document.language,
        "category": document.category,
        "meta": dict(document.meta or {}),
    }
    return current == _metadata_columns(metadata)


def current_metadata(document: Document) -> dict[str, Any]:
    """The document's metadata as the API takes it (columns + the type-specific JSON)."""
    return {
        "source_app": document.source_app,
        "source_id": document.source_id,
        "source": document.source,
        "title": document.title,
        "language": document.language,
        "category": document.category,
        **(document.meta or {}),
    }


async def get_document(session: AsyncSession, source_app: str, source_id: str) -> Document | None:
    return (
        await session.execute(
            select(Document).where(Document.source_app == source_app, Document.source_id == source_id)
        )
    ).scalar_one_or_none()


async def _check_duplicate_content(
    session: AsyncSession, metadata: Metadata, content_hash: str, exclude: Document | None = None
) -> None:
    """409 if another document of the same app already has exactly this content."""
    query = select(Document.title).where(
        Document.source_app == metadata.source_app, Document.content_hash == content_hash
    )
    if exclude is not None:
        query = query.where(Document.id != exclude.id)
    same_content = (await session.execute(query.limit(1))).scalar_one_or_none()
    if same_content is not None:
        raise ingest_error(
            status.HTTP_409_CONFLICT, "duplicate_content", f"Already added as {same_content!r}"
        )


async def _check_new(session: AsyncSession, metadata: Metadata, content: NewContent) -> Outcome | None:
    """For a create: an Outcome "unchanged" if exactly this document is already here (a repeated upload),
    else 409 for the same source_id, a document_id already in use, or the same content. None = go ahead."""
    document_id = metadata.document_id
    existing = (
        await session.execute(
            select(Document).where(
                or_(
                    (Document.source_app == metadata.source_app) & (Document.source_id == metadata.source_id),
                    Document.document_id == document_id,
                )
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        if (existing.source_app, existing.source_id) != (metadata.source_app, metadata.source_id):
            # a different source_id that slugs to the same document_id ("Post 1" vs "post-1")
            raise ingest_error(
                status.HTTP_409_CONFLICT,
                "document_id_taken",
                f"source_id maps to document_id {document_id!r}, which another source_id already uses",
            )
        if existing.content_hash == content.content_hash and same_metadata(existing, metadata):
            return _outcome(existing, "unchanged")
        raise already_exists()
    await _check_duplicate_content(session, metadata, content.content_hash)
    return None


async def _insert(session: AsyncSession, document: Document) -> None:
    session.add(document)
    await session.commit()


async def _store(storage: Storage, document_id: str, content: NewContent, version: int = 1) -> str:
    if content.path is not None:
        return await storage.save_file(document_id, content.file_type, content.path, version)
    return await storage.save_bytes(document_id, content.file_type, content.data or b"", version)


async def create_document(
    sessions: async_sessionmaker[AsyncSession],
    storage: Storage,
    metadata: Metadata,
    content: NewContent,
) -> Outcome:
    document_id = metadata.document_id
    async with sessions() as session:
        repeated = await _check_new(session, metadata, content)
    if repeated is not None:
        log.info("ingest: %s sent again unchanged", document_id)
        return repeated

    try:
        key = await _store(storage, document_id, content)
    except FileExistsError:
        # another request with the same document_id is being stored right now (or an orphaned file)
        log.warning("ingest: file already stored for %s", document_id)
        raise already_exists() from None

    document = Document(
        document_id=document_id,
        source_app=metadata.source_app,
        source_id=metadata.source_id,
        **_metadata_columns(metadata),
        file_path=key,
        file_type=content.file_type.value,
        original_filename=content.original_filename,
        size_bytes=content.size_bytes,
        content_hash=content.content_hash,
        version=1,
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
    return _outcome(document, "created")


def _now() -> datetime:
    return datetime.now(UTC)


async def _changed(session: AsyncSession, document: Document, values: dict[str, Any]) -> Document:
    """UPDATE the document only if its version is still the one read and the worker doesn't own it; sends it
    back to "received" (the pipeline then reuses every chunk that is still the same). Returns it re-read."""
    pk, version = document.id, document.version
    result = await session.execute(
        update(Document)
        .where(Document.id == pk, Document.version == version, Document.status.not_in(BUSY_STATUSES))
        .values(**values, status=DocumentStatus.RECEIVED.value, error=None, updated_at=_now())
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        await session.rollback()
        raise busy()
    await session.commit()
    return await session.get(Document, pk, populate_existing=True)


async def _load(session: AsyncSession, source_app: str, source_id: str) -> Document:
    document = await get_document(session, source_app, source_id)
    if document is None:
        raise not_found()
    if document.status in BUSY_STATUSES:
        raise busy()
    return document


async def replace_document(
    sessions: async_sessionmaker[AsyncSession],
    storage: Storage,
    metadata: Metadata,
    content: NewContent,
) -> Outcome:
    """PUT: new content and/or metadata for an existing document (404 if there is none)."""
    async with sessions() as session:
        document = await _load(session, metadata.source_app, metadata.source_id)
        await _check_duplicate_content(session, metadata, content.content_hash, exclude=document)
        same_content = document.content_hash == content.content_hash
        if same_content and same_metadata(document, metadata):
            return _outcome(document, "unchanged")
        if same_content:  # metadata only: nothing to store
            document = await _changed(session, document, _metadata_columns(metadata))
            log.info("ingest: %s metadata updated (version %d)", document.document_id, document.version)
            return _outcome(document, "updated")
        old_key, new_version, document_id = document.file_path, document.version + 1, document.document_id

    try:
        key = await _store(storage, document_id, content, new_version)
    except FileExistsError:
        raise busy() from None  # another replace of this document is being stored right now
    try:
        async with sessions() as session:
            document = await _changed(
                session,
                document,
                {
                    **_metadata_columns(metadata),
                    "file_path": key,
                    "file_type": content.file_type.value,
                    "original_filename": content.original_filename,
                    "size_bytes": content.size_bytes,
                    "content_hash": content.content_hash,
                    "version": new_version,
                },
            )
    except BaseException:
        await storage.delete_key(key)  # never leave a file without its row
        raise
    await storage.delete_key(old_key)
    log.info(
        "ingest: %s replaced (version %d, type=%s size=%d)",
        document.document_id,
        new_version,
        content.file_type.value,
        content.size_bytes,
    )
    return _outcome(document, "replaced")


def _validation_error(errors: list[dict]) -> RequestValidationError:
    return RequestValidationError(errors)


def _corrected_labels(current: dict | None, raw: Any) -> dict | None:
    """Apply a PATCH "labels" object to the stored corrections (422 if it is invalid)."""
    try:
        correction = LabelCorrection.model_validate(raw)
    except ValidationError as exc:
        errors = exc.errors(include_url=False)
        raise _validation_error([{**e, "loc": ("body", "labels", *e["loc"])} for e in errors]) from None
    merged = dict(current or {})
    for field in correction.model_fields_set:
        value = getattr(correction, field)
        if value is None:
            merged.pop(field, None)
        else:
            merged[field] = value
    return merged or None


async def patch_document(
    sessions: async_sessionmaker[AsyncSession], source_app: str, source_id: str, changes: dict[str, Any]
) -> Outcome:
    """PATCH: change some metadata fields (null removes an optional one) and/or correct the labels
    ({"labels": {"age_group": ..., "topics": [...]}}). The content stays."""
    changes = dict(changes)
    label_changes = changes.pop("labels", None)
    fixed = [k for k in IDENTITY_FIELDS if k in changes]
    if fixed:
        raise _validation_error(
            [
                {
                    "type": "value_error",
                    "loc": ("body", k),
                    "msg": f"{k} can't be changed; delete the document and add it again",
                    "input": changes[k],
                }
                for k in fixed
            ]
        )
    async with sessions() as session:
        document = await _load(session, source_app, source_id)
        merged = {k: v for k, v in {**current_metadata(document), **changes}.items() if v is not None}
        try:
            metadata = metadata_adapter.validate_python(merged)
        except ValidationError as exc:
            errors = exc.errors(include_url=False)
            raise _validation_error([{**e, "loc": ("body", *e["loc"][1:])} for e in errors]) from None
        overrides = document.label_overrides
        if label_changes is not None:
            overrides = _corrected_labels(overrides, label_changes)
        if same_metadata(document, metadata) and overrides == document.label_overrides:
            return _outcome(document, "unchanged")
        document = await _changed(
            session, document, {**_metadata_columns(metadata), "label_overrides": overrides}
        )
    changed = sorted(changes) + (["labels"] if label_changes is not None else [])
    log.info("ingest: %s metadata updated (%s)", document.document_id, ", ".join(changed))
    return _outcome(document, "updated")


async def _uploaded_keys(session: AsyncSession, document: Document) -> list[str]:
    rows = await session.execute(
        select(DocumentChunk.s3_key).where(
            DocumentChunk.document_pk == document.id, DocumentChunk.s3_key.is_not(None)
        )
    )
    return [k for k in rows.scalars() if k]


async def delete_document(
    sessions: async_sessionmaker[AsyncSession], storage: Storage, source_app: str, source_id: str
) -> tuple[str, int]:
    """DELETE: the row, its chunks and its files; its chunk files are queued for removal from the
    Knowledge Base. Returns (document_id, chunk files queued)."""
    async with sessions() as session:
        document = await _load(session, source_app, source_id)
        document_id = document.document_id
        queued = await queue_kb_deletions(session, document_id, await _uploaded_keys(session, document))
        await session.execute(delete(DocumentChunk).where(DocumentChunk.document_pk == document.id))
        result = await session.execute(
            delete(Document)
            .where(Document.id == document.id, Document.status.not_in(BUSY_STATUSES))
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            await session.rollback()
            raise busy()
        await session.commit()
    await storage.delete(document_id)
    log.info("ingest: %s deleted (%d chunk files to remove from the Knowledge Base)", document_id, queued)
    return document_id, queued


async def archive_document(
    sessions: async_sessionmaker[AsyncSession], source_app: str, source_id: str
) -> Outcome:
    """Out of search, kept for a restore: its chunk files are queued for removal, the chunks themselves
    (and the file) stay for review."""
    async with sessions() as session:
        document = await _load(session, source_app, source_id)
        if document.status == DocumentStatus.ARCHIVED.value:
            return _outcome(document, "unchanged")
        queued = await queue_kb_deletions(
            session, document.document_id, await _uploaded_keys(session, document)
        )
        await session.execute(
            update(DocumentChunk)
            .where(DocumentChunk.document_pk == document.id)
            .values(s3_key=None, kb_hash=None, kb_status=None, kb_status_reason=None)
        )
        result = await session.execute(
            update(Document)
            .where(Document.id == document.id, Document.status.not_in(BUSY_STATUSES))
            .values(status=DocumentStatus.ARCHIVED.value, error=None, updated_at=_now())
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            await session.rollback()
            raise busy()
        await session.commit()
        document = await session.get(Document, document.id, populate_existing=True)
    log.info("ingest: %s archived (%d chunk files to remove)", document.document_id, queued)
    return _outcome(document, "archived")


async def restore_document(
    sessions: async_sessionmaker[AsyncSession], source_app: str, source_id: str
) -> Outcome:
    """Back into search: processed again from its stored file."""
    async with sessions() as session:
        document = await _load(session, source_app, source_id)
        if document.status != DocumentStatus.ARCHIVED.value:
            raise ingest_error(status.HTTP_409_CONFLICT, "not_archived", "The document is not archived")
        document = await _changed(session, document, {})
    log.info("ingest: %s restored", document.document_id)
    return _outcome(document, "restored")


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
