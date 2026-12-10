"""Database reads/writes for feedback and the review queue."""

import uuid
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import String, cast, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.chat.ai.state import needs_review
from app.models import Conversation, Message, MessageFeedback
from app.observability.store import trace_ids_for_messages
from app.review.schemas import ReviewFeedback, ReviewItem

ReviewStatus = Literal["open", "reviewed"]
# extra value for the `flag` filter: answers the user rated "down"
FEEDBACK_DOWN = "feedback_down"


async def get_owned_message(
    session: AsyncSession, user_id: uuid.UUID, message_id: uuid.UUID
) -> Message | None:
    """The message, or None if it doesn't exist or isn't in one of this user's conversations."""
    return await session.scalar(
        select(Message)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(Message.id == message_id, Conversation.user_id == user_id)
    )


async def upsert_feedback(
    session: AsyncSession, message: Message, user_id: uuid.UUID, rating: str, comment: str | None
) -> MessageFeedback:
    """Create or replace the user's rating, and update the message's review state:

    - "down" puts the answer in the review queue (and reopens it if it was already reviewed before
      this negative rating arrived);
    - changing "down" back to "up" leaves the queue unless a review flag keeps it there.
    """
    feedback = await session.scalar(
        select(MessageFeedback).where(
            MessageFeedback.message_id == message.id, MessageFeedback.user_id == user_id
        )
    )
    previous = feedback.rating if feedback else None
    if feedback is None:
        feedback = MessageFeedback(message_id=message.id, user_id=user_id, rating=rating, comment=comment)
        session.add(feedback)
    else:
        feedback.rating = rating
        feedback.comment = comment

    if rating == "down":
        message.needs_review = True
        if previous != "down" and message.reviewed_at is not None:
            message.reviewed_at = None
            message.reviewed_by = None
    elif previous == "down":
        message.needs_review = needs_review(message.review_flags or [])
    await session.flush()
    return feedback


def _filters(status: ReviewStatus, flag: str | None) -> list:
    conditions = [Message.role == "assistant"]
    if flag == FEEDBACK_DOWN:
        conditions.append(
            exists().where(MessageFeedback.message_id == Message.id, MessageFeedback.rating == "down")
        )
    elif flag:
        # review_flags is a JSON list stored as text: ["a", "b"]. `flag` is checked against REVIEW_FLAGS
        # by the router, so it is a plain identifier.
        conditions.append(cast(Message.review_flags, String).like(f'%"{flag}"%'))
    else:
        conditions.append(Message.needs_review.is_(True))
    if status == "open":
        conditions.append(Message.reviewed_at.is_(None))
    else:
        conditions.append(Message.reviewed_at.is_not(None))
    return conditions


async def list_review(
    session: AsyncSession, status: ReviewStatus, flag: str | None, page: int, page_size: int
) -> tuple[list[ReviewItem], int]:
    """Assistant answers to review, newest first.

    Without `flag`: the queue (needs_review). With `flag`: every answer carrying that flag (so the
    informational "not_covered" can be browsed too), or rated "down" for FEEDBACK_DOWN.
    """
    conditions = _filters(status, flag)
    total = await session.scalar(select(func.count()).select_from(Message).where(*conditions))
    rows = (
        await session.execute(
            select(Message, Conversation.user_id)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .where(*conditions)
            .order_by(Message.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()

    ids = [m.id for m, _ in rows]
    feedback: dict[uuid.UUID, MessageFeedback] = {}
    if ids:
        for f in await session.scalars(select(MessageFeedback).where(MessageFeedback.message_id.in_(ids))):
            feedback[f.message_id] = f  # only the conversation owner can rate, so at most one per message
    traces = await trace_ids_for_messages(session, ids)
    items = [
        await _to_item(session, message, user_id, feedback.get(message.id), traces.get(message.id))
        for message, user_id in rows
    ]
    return items, total or 0


async def get_review_item(session: AsyncSession, message_id: uuid.UUID) -> ReviewItem | None:
    row = (
        await session.execute(
            select(Message, Conversation.user_id)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .where(Message.id == message_id, Message.role == "assistant")
        )
    ).first()
    if row is None:
        return None
    message, user_id = row
    feedback = await session.scalar(select(MessageFeedback).where(MessageFeedback.message_id == message.id))
    traces = await trace_ids_for_messages(session, [message.id])
    return await _to_item(session, message, user_id, feedback, traces.get(message.id))


async def mark_reviewed(
    session: AsyncSession, message_id: uuid.UUID, admin_id: uuid.UUID, note: str | None
) -> bool:
    """False if there is no such assistant message."""
    message = await session.get(Message, message_id)
    if message is None or message.role != "assistant":
        return False
    message.reviewed_at = datetime.now(UTC)
    message.reviewed_by = admin_id
    message.review_note = note
    await session.flush()
    return True


async def _to_item(
    session: AsyncSession,
    message: Message,
    user_id: uuid.UUID,
    feedback: MessageFeedback | None,
    trace_id: uuid.UUID | None = None,
) -> ReviewItem:
    question = await session.scalar(
        select(Message.content)
        .where(
            Message.conversation_id == message.conversation_id,
            Message.role == "user",
            Message.created_at <= message.created_at,
        )
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    return ReviewItem(
        id=message.id,
        conversation_id=message.conversation_id,
        user_id=user_id,
        created_at=message.created_at,
        question=question,
        answer=message.content,
        status=message.status,
        collection=message.collection,
        citations=message.citations or [],
        referral=message.referral,
        flags=message.review_flags or [],
        needs_review=message.needs_review,
        reviewed_at=message.reviewed_at,
        reviewed_by=message.reviewed_by,
        review_note=message.review_note,
        feedback=ReviewFeedback.model_validate(feedback) if feedback else None,
        trace_id=trace_id,
    )
