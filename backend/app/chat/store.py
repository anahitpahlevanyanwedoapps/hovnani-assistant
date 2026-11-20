"""Database reads/writes for chat. Every function takes a session; the router keeps sessions short."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Conversation, Message

HISTORY_LIMIT = 10
TITLE_CHARS = 60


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


async def recent_history(session: AsyncSession, conversation_id: uuid.UUID) -> list[dict]:
    """The last HISTORY_LIMIT saved messages, oldest first, as {"role", "content"} for the graph.

    Call it BEFORE saving the new question, so the question isn't sent twice.
    """
    rows = await session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc(), Message.role)
        .limit(HISTORY_LIMIT)
    )
    return [{"role": m.role, "content": m.content} for m in reversed(list(rows))]


def new_conversation(session: AsyncSession, user_id: uuid.UUID, first_question: str) -> Conversation:
    title = " ".join(first_question.split())[:TITLE_CHARS]
    # id set now (not at flush), because add_message() needs it right away
    conversation = Conversation(id=uuid.uuid4(), user_id=user_id, title=title, created_at=datetime.now(UTC))
    session.add(conversation)
    return conversation


def add_message(
    session: AsyncSession, conversation: Conversation, role: str, content: str, **extra
) -> Message:
    now = datetime.now(UTC)
    message = Message(conversation_id=conversation.id, role=role, content=content, created_at=now, **extra)
    conversation.updated_at = now
    session.add(message)
    return message


async def delete_conversation(session: AsyncSession, conversation: Conversation) -> None:
    # explicit message delete as well, so this works even if foreign keys were ever off
    await session.execute(delete(Message).where(Message.conversation_id == conversation.id))
    await session.delete(conversation)
