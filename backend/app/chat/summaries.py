"""Keeps each conversation's running summary of the messages outside the history window up to date.

The AI graph gets the last HISTORY_LIMIT messages as history. Everything older is covered by
`conversation.summary` (app/chat/ai/summary.py writes it). After each answer the chat router schedules
refresh_summary() as a background task, so the user never waits for it. Like the answer itself it never
holds a database session while the model works: short session to read, model call, short session to write.
A failure only logs a warning and keeps the old summary (the next answer tries again).
"""

import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.chat import store
from app.chat.ai.summary import summarize

log = logging.getLogger(__name__)

# at most this many new old messages per refresh (an old, long conversation catches up over a few answers)
MAX_MESSAGES_PER_REFRESH = 20


async def refresh_summary(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID, conversation_id: uuid.UUID
) -> None:
    try:
        async with sessions() as session:
            conversation = await store.get_owned_conversation(session, user_id, conversation_id)
            if conversation is None:
                return
            outside = await store.count_messages(session, conversation.id) - store.HISTORY_LIMIT
            start = conversation.summary_count
            if outside <= start:
                return  # every message outside the window is already summarized
            end = min(outside, start + MAX_MESSAGES_PER_REFRESH)
            messages = await store.oldest_messages(session, conversation.id, start, end)
            previous = conversation.summary

        text = await summarize(previous, messages)

        async with sessions() as session:
            conversation = await store.get_owned_conversation(session, user_id, conversation_id)
            if conversation is None or conversation.summary_count != start:
                return  # deleted, or another refresh got there first
            conversation.summary = text or None
            conversation.summary_count = end
            await session.commit()
        log.info("summary: now covers the oldest %s messages (%s chars)", end, len(text))
    except Exception as exc:
        log.warning("summary refresh failed (%s); keeping the old summary", type(exc).__name__)
