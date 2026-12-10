"""Database reads/writes for traces."""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import String, cast, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.settings import get_settings
from app.models import Trace

log = logging.getLogger(__name__)

Outcome = Literal["ok", "error", "timeout", "cancelled"]


def build_trace(
    tracer_result: dict,
    final_state: dict | None,
    *,
    request_id: str,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    message_id: uuid.UUID | None,
    outcome: Outcome,
    error_code: str | None = None,
) -> Trace:
    """A Trace row from GraphTracer.finish() and the graph's final state (None when the graph failed)."""
    final = final_state or {}
    route = final.get("route") or {}
    flags = list(dict.fromkeys(final.get("review_flags") or []))
    if not final:  # failed run: collect the flags the finished nodes reported
        flags = list(dict.fromkeys(f for s in tracer_result["spans"] for f in s.get("flags") or []))
    return Trace(
        request_id=request_id,
        created_at=tracer_result["started_at"],
        user_id=user_id,
        conversation_id=conversation_id,
        message_id=message_id,
        outcome=outcome,
        error_code=error_code,
        status=final.get("status"),
        route_intent=route.get("intent"),
        collection=final.get("collection"),
        path=tracer_result["path"],
        review_flags=flags,
        prompt_versions=final.get("prompt_versions") or {},
        models=tracer_result["models"],
        llm_calls=tracer_result["llm_calls"],
        input_tokens=tracer_result["input_tokens"],
        output_tokens=tracer_result["output_tokens"],
        cost_usd=tracer_result["cost_usd"],
        cost_complete=tracer_result["cost_complete"],
        duration_ms=tracer_result["duration_ms"],
        spans=tracer_result["spans"],
    )


async def save_trace(sessions: async_sessionmaker[AsyncSession], trace: Trace) -> None:
    """Save it in its own short session and delete traces older than TRACE_RETENTION_DAYS.

    Never raises: losing a trace must not break the chat (the failure is logged)."""
    try:
        async with sessions() as session:
            session.add(trace)
            cutoff = datetime.now(UTC) - timedelta(days=get_settings().trace_retention_days)
            await session.execute(delete(Trace).where(Trace.created_at < cutoff))
            await session.commit()
    except Exception:
        log.exception("Could not save the trace of request %s", trace.request_id)


def _filters(
    outcome: str | None,
    flag: str | None,
    min_ms: int | None,
    request_id: str | None,
    message_id: uuid.UUID | None,
) -> list:
    conditions = []
    if outcome == "problem":  # anything that didn't end normally, or a fallback / error flag
        conditions.append(
            (Trace.outcome != "ok")
            | cast(Trace.review_flags, String).like("%error%")
            | cast(Trace.review_flags, String).like("%fallback%")
        )
    elif outcome:
        conditions.append(Trace.outcome == outcome)
    if flag:
        # review_flags is a JSON list stored as text; `flag` is a checked identifier (router)
        conditions.append(cast(Trace.review_flags, String).like(f'%"{flag}"%'))
    if min_ms is not None:
        conditions.append(Trace.duration_ms >= min_ms)
    if request_id:
        conditions.append(Trace.request_id == request_id)
    if message_id:
        conditions.append(Trace.message_id == message_id)
    return conditions


async def list_traces(
    session: AsyncSession,
    *,
    outcome: str | None,
    flag: str | None,
    min_ms: int | None,
    request_id: str | None,
    message_id: uuid.UUID | None,
    page: int,
    page_size: int,
) -> tuple[list[Trace], int]:
    """Newest first."""
    conditions = _filters(outcome, flag, min_ms, request_id, message_id)
    total = await session.scalar(select(func.count()).select_from(Trace).where(*conditions))
    rows = await session.scalars(
        select(Trace)
        .where(*conditions)
        .order_by(Trace.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(rows), total or 0


async def get_trace(session: AsyncSession, trace_id: uuid.UUID) -> Trace | None:
    return await session.get(Trace, trace_id)


async def trace_ids_for_messages(
    session: AsyncSession, message_ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """{assistant message id: id of its trace} (for the review page)."""
    if not message_ids:
        return {}
    rows = await session.execute(select(Trace.message_id, Trace.id).where(Trace.message_id.in_(message_ids)))
    return {message_id: trace_id for message_id, trace_id in rows.all()}
