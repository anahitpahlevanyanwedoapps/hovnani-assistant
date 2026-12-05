"""Feedback and review endpoints. Mounted under /api by app.main.

POST /messages/{id}/feedback      the conversation owner rates an assistant answer (👍 / 👎 + comment)
GET  /admin/review                superusers: flagged answers, newest first
POST /admin/review/{id}           superusers: mark an answer reviewed (with an optional note)
"""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.backend import current_active_user, current_superuser
from app.chat.ai.state import REVIEW_FLAGS
from app.core.db import get_async_session
from app.models import User
from app.review import store
from app.review.schemas import PAGE_SIZE, FeedbackIn, FeedbackOut, MarkReviewedIn, ReviewItem, ReviewPage

router = APIRouter()

FlagFilter = Literal[REVIEW_FLAGS + (store.FEEDBACK_DOWN,)]  # type: ignore[valid-type]


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")


@router.post("/messages/{message_id}/feedback", response_model=FeedbackOut, tags=["feedback"])
async def send_feedback(
    message_id: uuid.UUID,
    body: FeedbackIn,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    """Rate an answer. Sending again replaces the earlier rating. Only the conversation owner, only
    assistant messages (someone else's message answers 404, a user message 400 `not_an_answer`)."""
    message = await store.get_owned_message(session, user.id, message_id)
    if message is None:
        raise _not_found()
    if message.role != "assistant":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="not_an_answer")
    feedback = await store.upsert_feedback(session, message, user.id, body.rating, body.comment)
    await session.commit()
    return FeedbackOut(
        message_id=message.id,
        rating=feedback.rating,
        comment=feedback.comment,
        created_at=feedback.created_at,
    )


admin = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(current_superuser)])


@admin.get("/review", response_model=ReviewPage)
async def list_review(
    review_status: Literal["open", "reviewed"] = Query("open", alias="status"),
    flag: FlagFilter | None = None,
    page: int = Query(1, ge=1),
    session: AsyncSession = Depends(get_async_session),
):
    items, total = await store.list_review(session, review_status, flag, page, PAGE_SIZE)
    return ReviewPage(items=items, total=total, page=page, page_size=PAGE_SIZE)


@admin.post("/review/{message_id}", response_model=ReviewItem)
async def mark_reviewed(
    message_id: uuid.UUID,
    body: MarkReviewedIn,
    admin_user: User = Depends(current_superuser),
    session: AsyncSession = Depends(get_async_session),
):
    if not await store.mark_reviewed(session, message_id, admin_user.id, body.note):
        raise _not_found()
    await session.commit()
    item = await store.get_review_item(session, message_id)
    if item is None:  # deleted in the meantime
        raise _not_found()
    return item


router.include_router(admin)
