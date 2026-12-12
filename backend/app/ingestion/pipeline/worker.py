"""The ingestion worker: moves documents through the pipeline by status.

    received  --process_received-->  chunked    (extract, choose chunker, split, enrich; chunks in SQLite)
    chunked   --upload_chunked--->   ingesting  (changed chunk files + metadata to S3, IngestKnowledgeBase...)
    ingesting --poll_ingesting--->   ready      (every chunk INDEXED) or failed
    kb_deletions --remove_obsolete-->           (DeleteKnowledgeBaseDocuments + S3 delete, then the row)

Updates: chunk files are named by the sha256 of their text. Re-chunking (a replaced file, new metadata,
--reprocess) keeps the upload state of every chunk whose text is unchanged, so it is not uploaded and
embedded again; chunks whose text is gone are queued in kb_deletions and removed from the Knowledge Base
before anything new is uploaded (so search never mixes old and new text for long).

Each document is claimed with an atomic status change (received -> processing, chunked -> uploading), so it is
processed once. Run ONE worker: inside the backend (INGEST_WORKER_ENABLED=true; the backend runs one uvicorn
process) or by hand:

    uv run python -m app.ingestion.pipeline.worker --once            # one pass over every status
    uv run python -m app.ingestion.pipeline.worker                   # keep running
    uv run python -m app.ingestion.pipeline.worker --reprocess <document_id>   # chunk a document again

SQLite allows one writer, so DB sessions are short and never open while a file is read or AWS is called.
Logs carry ids, counts and statuses only, never document text.
"""

import argparse
import asyncio
import contextlib
import hashlib
import json
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.settings import Settings, get_settings
from app.ingestion.kb_deletions import queue_kb_deletions
from app.ingestion.models import Document, DocumentChunk, DocumentStatus, KbDeletion
from app.ingestion.pipeline import enrich
from app.ingestion.pipeline.chunkers import choose_chunker
from app.ingestion.pipeline.enrich import DocumentInfo
from app.ingestion.pipeline.extract import extract
from app.ingestion.pipeline.kb_writer import KnowledgeWriter, WriterError, get_writer
from app.ingestion.pipeline.types import ChunkSettings, PipelineError
from app.ingestion.storage import Storage, get_storage
from app.knowledge.labels import chunk_age_group, document_labels

log = logging.getLogger(__name__)

# documents handled per status in one pass (the rest wait for the next pass)
BATCH = 5
# obsolete chunk files removed per pass, and how often a failing removal is tried before it is left (with
# its error) in kb_deletions for a person to look at
DELETE_BATCH = 100
MAX_DELETE_ATTEMPTS = 20
INDEXED = "INDEXED"
# Bedrock statuses that mean the chunk will not become searchable
KB_FAILED = {
    "FAILED",
    "PARTIALLY_INDEXED",
    "METADATA_PARTIALLY_INDEXED",
    "METADATA_UPDATE_FAILED",
    "IGNORED",
    "NOT_FOUND",
}


def _now() -> datetime:
    return datetime.now(UTC)


def _info(doc: Document) -> DocumentInfo:
    return DocumentInfo(
        pk=doc.id,
        document_id=doc.document_id,
        source_app=doc.source_app,
        source_id=doc.source_id,
        source=doc.source,
        title=doc.title,
        language=doc.language,
        category=doc.category,
        meta=dict(doc.meta or {}),
        file_type=doc.file_type,
        file_path=doc.file_path,
        labels=dict(doc.labels) if doc.labels else None,
        label_overrides=dict(doc.label_overrides) if doc.label_overrides else None,
    )


async def _ids(sessions: async_sessionmaker[AsyncSession], status: DocumentStatus) -> list[uuid.UUID]:
    async with sessions() as s:
        rows = await s.execute(
            select(Document.id)
            .where(Document.status == status.value)
            .order_by(Document.created_at)
            .limit(BATCH)
        )
        return list(rows.scalars())


async def _claim(
    sessions: async_sessionmaker[AsyncSession], pk: uuid.UUID, old: DocumentStatus, new: DocumentStatus
) -> DocumentInfo | None:
    """old -> new only if the document is still in `old` (another pass may have taken it)."""
    async with sessions() as s:
        result = await s.execute(
            update(Document)
            .where(Document.id == pk, Document.status == old.value)
            .values(status=new.value, error=None, updated_at=_now())
        )
        await s.commit()
        if result.rowcount != 1:
            return None
        doc = await s.get(Document, pk)
        return _info(doc) if doc else None


async def _finish(
    sessions: async_sessionmaker[AsyncSession],
    pk: uuid.UUID,
    status: DocumentStatus,
    error: str | None = None,
    only_from: DocumentStatus | None = None,
) -> None:
    """Set the status. `only_from`: only if the document is still in that status (the API may have
    replaced, changed or archived it meanwhile; then the new state wins)."""
    query = update(Document).where(Document.id == pk)
    if only_from is not None:
        query = query.where(Document.status == only_from.value)
    async with sessions() as s:
        await s.execute(query.values(status=status.value, error=error, updated_at=_now()))
        await s.commit()


# ---------- received -> chunked ----------


def build_chunks(path: Path, doc: DocumentInfo, settings: Settings) -> tuple[list[DocumentChunk], dict]:
    """Extract, choose the chunker, split, label and enrich (blocking: run it in a thread). No DB access.
    Returns the chunk rows and the document's automatic labels. A person's age_group correction applies
    to every chunk; otherwise each chunk gets the single age group it names, else the document's."""
    extracted = extract(path, doc.file_type)
    chunker = choose_chunker(doc.source, doc.file_type)
    chunks = chunker(
        extracted,
        ChunkSettings(
            max_chars=settings.ingest_chunk_max_chars, overlap_chars=settings.ingest_chunk_overlap_chars
        ),
    )
    if len(chunks) > settings.ingest_max_chunks:
        raise PipelineError(
            "too_many_chunks",
            f"{len(chunks)} chunks, more than INGEST_MAX_CHUNKS={settings.ingest_max_chunks}",
        )
    labels = document_labels(doc.title, "\n\n".join(c.text for c in chunks))
    corrected_age = (doc.label_overrides or {}).get("age_group")
    rows: list[DocumentChunk] = []
    seen: set[str] = set()
    for chunk in chunks:
        text = enrich.chunk_text(doc, chunk)
        content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if content_hash in seen:  # the exact same text twice (header included): one copy is enough
            continue
        seen.add(content_hash)
        rows.append(
            DocumentChunk(
                document_pk=doc.pk,
                chunk_index=len(rows),
                text=text,
                page=chunk.page,
                section=chunk.section[:500] if chunk.section else None,
                char_count=len(text),
                content_hash=content_hash,
                age_group=corrected_age or chunk_age_group(chunk.text, labels["age_group"]),
            )
        )
    return rows, labels


def upload_hash(key: str, text: str, attributes: dict[str, str]) -> str:
    """What makes an upload different: the key, the embedded text and the metadata sidecar."""
    payload = "\n".join([key, text, json.dumps(attributes, ensure_ascii=False, sort_keys=True)])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def _replace_chunks(s: AsyncSession, doc: DocumentInfo, rows: list[DocumentChunk]) -> tuple[int, int]:
    """Swap the document's chunk rows for `rows`. A new chunk with the same text as an uploaded old one
    keeps that upload (s3_key, kb_hash, kb_status); uploaded old chunks no longer present are queued for
    removal. Returns (reused, queued for removal)."""
    old = (
        await s.execute(
            select(
                DocumentChunk.content_hash,
                DocumentChunk.s3_key,
                DocumentChunk.kb_hash,
                DocumentChunk.kb_status,
                DocumentChunk.kb_status_reason,
            ).where(DocumentChunk.document_pk == doc.pk)
        )
    ).all()
    new_hashes = {r.content_hash for r in rows}
    keep: dict[str, object] = {}
    obsolete: list[str] = []
    for o in old:
        if not o.s3_key:
            continue
        if o.content_hash in new_hashes and o.content_hash not in keep:
            keep[o.content_hash] = o
        else:
            obsolete.append(o.s3_key)
    for row in rows:
        o = keep.get(row.content_hash)
        if o is not None:
            row.s3_key, row.kb_hash = o.s3_key, o.kb_hash
            row.kb_status, row.kb_status_reason = o.kb_status, o.kb_status_reason
    await s.execute(delete(DocumentChunk).where(DocumentChunk.document_pk == doc.pk))
    await s.flush()
    s.add_all(rows)
    queued = await queue_kb_deletions(s, doc.document_id, obsolete)
    return len(keep), queued


async def process_received(
    sessions: async_sessionmaker[AsyncSession], storage: Storage, settings: Settings
) -> int:
    done = 0
    for pk in await _ids(sessions, DocumentStatus.RECEIVED):
        doc = await _claim(sessions, pk, DocumentStatus.RECEIVED, DocumentStatus.PROCESSING)
        if doc is None:
            continue
        try:
            async with storage.local_path(doc.file_path) as path:
                rows, labels = await asyncio.to_thread(build_chunks, path, doc, settings)
        except PipelineError as exc:
            log.info("ingest: %s failed while processing (%s)", doc.document_id, exc.code)
            await _finish(sessions, pk, DocumentStatus.FAILED, f"{exc.code}: {exc.message}")
            continue
        except Exception as exc:
            log.exception("ingest: %s failed while processing", doc.document_id)
            await _finish(sessions, pk, DocumentStatus.FAILED, f"internal_error: {type(exc).__name__}")
            continue
        async with sessions() as s:
            reused, removed = await _replace_chunks(s, doc, rows)
            await s.execute(
                update(Document)
                .where(Document.id == pk)
                .values(status=DocumentStatus.CHUNKED.value, labels=labels, error=None, updated_at=_now())
            )
            await s.commit()
        log.info(
            "ingest: %s chunked (%d chunks, %d unchanged and already uploaded, %d to remove)",
            doc.document_id,
            len(rows),
            reused,
            removed,
        )
        done += 1
    return done


# ---------- chunked -> ingesting ----------


async def upload_chunked(
    sessions: async_sessionmaker[AsyncSession], writer: KnowledgeWriter | None, settings: Settings
) -> int:
    if writer is None:  # KB_WRITER_PROVIDER=none: documents stay "chunked"
        return 0
    done = 0
    for pk in await _ids(sessions, DocumentStatus.CHUNKED):
        doc = await _claim(sessions, pk, DocumentStatus.CHUNKED, DocumentStatus.UPLOADING)
        if doc is None:
            continue
        async with sessions() as s:
            chunks = list(
                (
                    await s.execute(
                        select(DocumentChunk)
                        .where(DocumentChunk.document_pk == pk)
                        .order_by(DocumentChunk.chunk_index)
                    )
                ).scalars()
            )
        # (chunk, key, attributes, upload hash) of every chunk that is not already in the Knowledge Base as is
        changed = []
        for chunk in chunks:
            key = enrich.s3_key(settings.ingest_s3_prefix, doc, chunk.content_hash)
            attributes = enrich.kb_metadata(doc, chunk.page, chunk.section, chunk.age_group)
            kb_hash = upload_hash(key, chunk.text, attributes)
            if not (chunk.s3_key == key and chunk.kb_hash == kb_hash and chunk.kb_status == INDEXED):
                changed.append((chunk, key, attributes, kb_hash))
        try:
            uris = [await writer.put_chunk(key, c.text, attributes) for c, key, attributes, _ in changed]
            if uris:
                await writer.ingest(uris)
        except WriterError as exc:
            if exc.permanent:
                log.warning("ingest: %s upload failed (%s)", doc.document_id, exc.code)
                await _finish(sessions, pk, DocumentStatus.FAILED, f"kb_upload_failed: {exc}")
            else:  # throttling, network: try again on the next pass
                log.warning("ingest: %s upload will be retried (%s)", doc.document_id, exc.code)
                await _finish(sessions, pk, DocumentStatus.CHUNKED, f"retrying: {exc}")
            continue
        async with sessions() as s:
            for chunk, key, _, kb_hash in changed:
                await s.execute(
                    update(DocumentChunk)
                    .where(DocumentChunk.id == chunk.id)
                    .values(s3_key=key, kb_hash=kb_hash, kb_status="PENDING", kb_status_reason=None)
                )
            # a chunk whose key changed (the document moved to another category) leaves its old file behind
            await queue_kb_deletions(
                s, doc.document_id, [c.s3_key for c, key, _, _ in changed if c.s3_key and c.s3_key != key]
            )
            await s.execute(
                update(Document)
                .where(Document.id == pk)
                .values(status=DocumentStatus.INGESTING.value, error=None, updated_at=_now())
            )
            await s.commit()
        log.info(
            "ingest: %s uploaded %d changed chunks (%d unchanged, not embedded again), indexing",
            doc.document_id,
            len(changed),
            len(chunks) - len(changed),
        )
        done += 1
    return done


# ---------- ingesting -> ready | failed ----------


async def poll_ingesting(
    sessions: async_sessionmaker[AsyncSession], writer: KnowledgeWriter | None, settings: Settings
) -> int:
    if writer is None:
        return 0
    done = 0
    for pk in await _ids(sessions, DocumentStatus.INGESTING):
        async with sessions() as s:
            doc = await s.get(Document, pk)
            if doc is None or doc.status != DocumentStatus.INGESTING.value:
                continue
            document_id, since = doc.document_id, doc.updated_at
            chunks = list(
                (
                    await s.execute(
                        select(DocumentChunk.id, DocumentChunk.chunk_index, DocumentChunk.s3_key).where(
                            DocumentChunk.document_pk == pk
                        )
                    )
                ).all()
            )
        try:
            statuses = await writer.statuses([writer.uri(c.s3_key) for c in chunks if c.s3_key])
        except WriterError as exc:
            log.warning("ingest: %s status check failed (%s), will retry", document_id, exc.code)
            continue
        failed: list[tuple[int, str, str | None]] = []
        indexed = 0
        async with sessions() as s:
            for chunk in chunks:
                if chunk.s3_key:
                    status, reason = statuses.get(writer.uri(chunk.s3_key), ("UNKNOWN", None))
                else:
                    status, reason = "NOT_FOUND", "never uploaded"
                await s.execute(
                    update(DocumentChunk)
                    .where(DocumentChunk.id == chunk.id)
                    .values(kb_status=status, kb_status_reason=reason[:1000] if reason else None)
                )
                if status == INDEXED:
                    indexed += 1
                elif status in KB_FAILED:
                    failed.append((chunk.chunk_index, status, reason))
            await s.commit()
        if failed:
            index, status, reason = failed[0]
            error = f"kb_failed: {len(failed)} of {len(chunks)} chunks not indexed (chunk {index}: {status}"
            error += f", {reason[:300]})" if reason else ")"
            log.warning("ingest: %s failed in the Knowledge Base (%d chunks)", document_id, len(failed))
            await _finish(sessions, pk, DocumentStatus.FAILED, error, only_from=DocumentStatus.INGESTING)
        elif indexed == len(chunks):
            log.info("ingest: %s ready (%d chunks indexed)", document_id, indexed)
            await _finish(sessions, pk, DocumentStatus.READY, only_from=DocumentStatus.INGESTING)
        elif _now() - since > timedelta(minutes=settings.ingest_kb_timeout_minutes):
            log.warning(
                "ingest: %s timed out while indexing (%d of %d indexed)", document_id, indexed, len(chunks)
            )
            await _finish(
                sessions,
                pk,
                DocumentStatus.FAILED,
                f"kb_timeout: {indexed} of {len(chunks)} chunks indexed after "
                f"{settings.ingest_kb_timeout_minutes:g} minutes",
                only_from=DocumentStatus.INGESTING,
            )
        else:
            continue
        done += 1
    return done


# ---------- kb_deletions -> removed ----------


async def remove_obsolete(sessions: async_sessionmaker[AsyncSession], writer: KnowledgeWriter | None) -> int:
    """Remove queued chunk files from the Knowledge Base and S3. Returns how many were removed."""
    if writer is None:  # nothing was uploaded with KB_WRITER_PROVIDER=none
        return 0
    async with sessions() as s:
        # a key that is in use again (the same text came back before its removal ran) must stay
        in_use = select(DocumentChunk.s3_key).where(DocumentChunk.s3_key.is_not(None))
        await s.execute(delete(KbDeletion).where(KbDeletion.s3_key.in_(in_use)))
        await s.commit()
        rows = (
            await s.execute(
                select(KbDeletion.id, KbDeletion.s3_key, KbDeletion.document_id)
                .where(KbDeletion.attempts < MAX_DELETE_ATTEMPTS)
                .order_by(KbDeletion.created_at)
                .limit(DELETE_BATCH)
            )
        ).all()
    if not rows:
        return 0
    ids = [r.id for r in rows]
    try:
        await writer.delete([r.s3_key for r in rows])
    except WriterError as exc:
        log.warning("ingest: removing %d obsolete chunks failed (%s), will retry", len(rows), exc.code)
        async with sessions() as s:
            await s.execute(
                update(KbDeletion)
                .where(KbDeletion.id.in_(ids))
                .values(attempts=KbDeletion.attempts + 1, error=str(exc)[:500])
            )
            await s.commit()
        return 0
    async with sessions() as s:
        await s.execute(delete(KbDeletion).where(KbDeletion.id.in_(ids)))
        await s.commit()
    log.info(
        "ingest: removed %d obsolete chunks from the Knowledge Base (%s)",
        len(rows),
        ", ".join(sorted({r.document_id for r in rows})),
    )
    return len(rows)


# ---------- running it ----------


async def recover_interrupted(sessions: async_sessionmaker[AsyncSession]) -> None:
    """A worker stopped mid-step (restart, crash) leaves documents in processing/uploading: hand them back
    to the step before. Both steps can be re-run safely (chunks are replaced, S3 keys overwritten)."""
    async with sessions() as s:
        for old, new in (
            (DocumentStatus.PROCESSING, DocumentStatus.RECEIVED),
            (DocumentStatus.UPLOADING, DocumentStatus.CHUNKED),
        ):
            result = await s.execute(
                update(Document)
                .where(Document.status == old.value)
                .values(status=new.value, updated_at=_now())
            )
            if result.rowcount:
                log.info("ingest: %d documents back from %s to %s", result.rowcount, old.value, new.value)
        await s.commit()


async def run_once(
    sessions: async_sessionmaker[AsyncSession],
    storage: Storage,
    writer: KnowledgeWriter | None,
    settings: Settings | None = None,
) -> dict[str, int]:
    """One pass over every status. Returns how many documents moved on in each step."""
    settings = settings or get_settings()
    return {
        "chunked": await process_received(sessions, storage, settings),
        # before uploading: old text leaves search before (or as) the new text arrives
        "removed": await remove_obsolete(sessions, writer),
        "uploaded": await upload_chunked(sessions, writer, settings),
        "finished": await poll_ingesting(sessions, writer, settings),
    }


async def run_forever(
    sessions: async_sessionmaker[AsyncSession],
    storage: Storage,
    writer: KnowledgeWriter | None,
    stop: asyncio.Event,
) -> None:
    settings = get_settings()
    await recover_interrupted(sessions)
    log.info("ingest: worker started (writer=%s)", settings.kb_writer_provider)
    while not stop.is_set():
        try:
            moved = await run_once(sessions, storage, writer, settings)
            if any(moved.values()):
                continue  # more may be waiting: go again at once
        except Exception:
            log.exception("ingest: worker pass failed; trying again later")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=settings.ingest_worker_interval_seconds)
    log.info("ingest: worker stopped")


@asynccontextmanager
async def worker_lifespan(_app) -> AsyncIterator[None]:
    """FastAPI lifespan: runs the worker in the background when INGEST_WORKER_ENABLED=true."""
    if not get_settings().ingest_worker_enabled:
        yield
        return
    from app.core.db import session_maker

    stop = asyncio.Event()
    task = asyncio.create_task(run_forever(session_maker, get_storage(), get_writer(), stop))
    try:
        yield
    finally:
        stop.set()
        try:
            await asyncio.wait_for(task, timeout=30)
        except TimeoutError:
            task.cancel()


async def reprocess(sessions: async_sessionmaker[AsyncSession], document_id: str) -> bool:
    """Send a document back to "received" (e.g. after a fix or new chunk settings); chunks are rebuilt, and
    only chunks that changed are uploaded again."""
    async with sessions() as s:
        result = await s.execute(
            update(Document)
            .where(Document.document_id == document_id)
            .values(status=DocumentStatus.RECEIVED.value, error=None, updated_at=_now())
        )
        await s.commit()
        return result.rowcount == 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the ingestion worker")
    parser.add_argument("--once", action="store_true", help="one pass over every status, then exit")
    parser.add_argument("--reprocess", metavar="DOCUMENT_ID", help="send one document back to 'received'")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    from app.core.db import session_maker

    async def go() -> None:
        if args.reprocess:
            found = await reprocess(session_maker, args.reprocess)
            print("sent back to 'received'" if found else f"no document {args.reprocess!r}")  # noqa: T201
            return
        if args.once:
            await recover_interrupted(session_maker)
            print(await run_once(session_maker, get_storage(), get_writer()))  # noqa: T201
            return
        await run_forever(session_maker, get_storage(), get_writer(), asyncio.Event())

    asyncio.run(go())


if __name__ == "__main__":
    main()
