"""The kb_deletions queue: chunk files that must leave the Knowledge Base (and S3). Filled by the pipeline
(replaced or moved chunks) and the API (deleted or archived documents); emptied by the worker step
`remove_obsolete` (app/ingestion/pipeline/worker.py)."""

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime

from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.models import KbDeletion


async def queue_kb_deletions(session: AsyncSession, document_id: str, keys: Iterable[str | None]) -> int:
    """Add these S3 keys to the queue (a key already queued is skipped). The caller commits."""
    unique = sorted({k for k in keys if k})
    if not unique:
        return 0
    t = datetime.now(UTC)
    await session.execute(
        insert(KbDeletion)
        .values(
            [
                {"id": uuid.uuid4(), "s3_key": k, "document_id": document_id, "attempts": 0, "created_at": t}
                for k in unique
            ]
        )
        .on_conflict_do_nothing(index_elements=["s3_key"])
    )
    return len(unique)
