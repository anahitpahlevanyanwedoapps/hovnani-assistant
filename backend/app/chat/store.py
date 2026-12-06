"""Database reads/writes for chat. Every function takes a session; the router keeps sessions short."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Conversation, Message, MessageFeedback

HISTORY_LIMIT = 10
TITLE_CHARS = 60

_last_timestamp = datetime.min.replace(tzinfo=UTC)


def _now() -> datetime:
    """datetime.now(UTC), but strictly increasing within this process.

    On Windows the clock only advances every ~15 ms, so two writes could get the same timestamp and
    "newest first" / "oldest first" ordering would become random. (One backend process; SQLite.)
    """
    global _last_timestamp
    now = datetime.now(UTC)
    _last_timestamp = now if now > _last_timestamp else _last_timestamp + timedelta(microseconds=1)
    return _last_timestamp


async def get_owned_conversation(
    session: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID
) -> Conversation | None:
    """The conversation, or None if it doesn't exist OR isn't this user's (callers answer 404 for both)."""
    return await session.scalar(
        select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user_id)
    )


async def list_conversations(session: AsyncSession, user_id: uuid.UUID) -> list[Conversation]:
    rows = await session.scalars(
        select(Conversation).where(Conversation.user_id == user_id).order_by(Conversation.updated_at.desc())
    )
    return list(rows)


async def list_messages(session: AsyncSession, conversation_id: uuid.UUID) -> list[Message]:
    rows = await session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at, Message.role.desc())  # same timestamp: "user" before "assistant"
    )
    return list(rows)


async def my_ratings(
    session: AsyncSession, user_id: uuid.UUID, message_ids: list[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """{message id: "up" | "down"} for the messages this user rated."""
    if not message_ids:
        return {}
    rows = await session.execute(
        select(MessageFeedback.message_id, MessageFeedback.rating).where(
            MessageFeedback.user_id == user_id, MessageFeedback.message_id.in_(message_ids)
        )
    )
    return {message_id: rating for message_id, rating in rows.all()}


async def recent_history(session: AsyncSession, conversation_id: uuid.UUID) -> list[dict]:
    """The last HISTORY_LIMIT saved messages, oldest first, as {"role", "content"} for the graph.
    An assistant message that asked for a fact also carries "asked_fact" (see app/chat/ai/facts.py).

    Call it BEFORE saving the new question, so the question isn't sent twice.
    """
    rows = await session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc(), Message.role)
        .limit(HISTORY_LIMIT)
    )
    return [_turn(m) for m in reversed(list(rows))]


def _turn(m: Message) -> dict:
    turn = {"role": m.role, "content": m.content}
    if m.asked_fact:
        turn["asked_fact"] = m.asked_fact
    return turn


def new_conversation(session: AsyncSession, user_id: uuid.UUID, first_question: str) -> Conversation:
    title = " ".join(first_question.split())[:TITLE_CHARS]
    # id set now (not at flush), because add_message() needs it right away
    conversation = Conversation(id=uuid.uuid4(), user_id=user_id, title=title, created_at=_now())
    session.add(conversation)
    return conversation


def add_message(
    session: AsyncSession, conversation: Conversation, role: str, content: str, **extra
) -> Message:
    now = _now()
    message = Message(conversation_id=conversation.id, role=role, content=content, created_at=now, **extra)
    conversation.updated_at = now
    session.add(message)
    return message


async def delete_conversation(session: AsyncSession, conversation: Conversation) -> None:
    # explicit deletes as well, so this works even if foreign keys were ever off
    message_ids = select(Message.id).where(Message.conversation_id == conversation.id)
    await session.execute(delete(MessageFeedback).where(MessageFeedback.message_id.in_(message_ids)))
    await session.execute(delete(Message).where(Message.conversation_id == conversation.id))
    await session.delete(conversation)


async def count_messages(session: AsyncSession, conversation_id: uuid.UUID) -> int:
    return await session.scalar(
        select(func.count()).select_from(Message).where(Message.conversation_id == conversation_id)
    )


async def oldest_messages(
    session: AsyncSession, conversation_id: uuid.UUID, start: int, end: int
) -> list[dict]:
    """Messages start..end-1 counted from the oldest, as {"role", "content"} (for the summary)."""
    rows = await session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at, Message.role.desc())  # same order as list_messages
        .offset(start)
        .limit(max(end - start, 0))
    )
    return [{"role": m.role, "content": m.content} for m in rows]
