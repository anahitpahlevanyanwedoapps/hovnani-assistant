"""Admin trace endpoints (superusers only). Mounted under /api by app.main.

GET /admin/traces          traced chat requests, newest first, with filters
GET /admin/traces/{id}     one trace with its spans
"""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.backend import current_superuser
from app.chat.ai.state import REVIEW_FLAGS
from app.core.db import get_async_session
from app.observability import store
from app.observability.schemas import PAGE_SIZE, TraceDetail, TracePage, TraceSummary

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(current_superuser)])

FlagFilter = Literal[REVIEW_FLAGS]  # type: ignore[valid-type]
# "problem" = not "ok", or any *_error / *fallback flag
OutcomeFilter = Literal["ok", "error", "timeout", "cancelled", "problem"]


@router.get("/traces", response_model=TracePage)
async def list_traces(
    outcome: OutcomeFilter | None = None,
    flag: FlagFilter | None = None,
    min_ms: int | None = Query(None, alias="minMs", ge=0),
    request_id: str | None = Query(None, alias="requestId", max_length=64),
    message_id: uuid.UUID | None = Query(None, alias="messageId"),
    page: int = Query(1, ge=1),
    session: AsyncSession = Depends(get_async_session),
):
    items, total = await store.list_traces(
        session,
        outcome=outcome,
        flag=flag,
        min_ms=min_ms,
        request_id=request_id.strip() if request_id else None,
        message_id=message_id,
        page=page,
        page_size=PAGE_SIZE,
    )
    return TracePage(
        items=[TraceSummary.model_validate(t) for t in items], total=total, page=page, page_size=PAGE_SIZE
    )


@router.get("/traces/{trace_id}", response_model=TraceDetail)
async def get_trace(trace_id: uuid.UUID, session: AsyncSession = Depends(get_async_session)):
    trace = await store.get_trace(session, trace_id)
    if trace is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return TraceDetail.model_validate(trace)
