"""Chat endpoints. Mounted under /api by app.main. Every route needs a signed-in user."""

import asyncio
import logging
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.backend import current_active_user
from app.chat import store, summaries
from app.chat.ai.confidence import compute_confidence
from app.chat.ai.facts import memory_facts
from app.chat.ai.graph import graph
from app.chat.ai.state import needs_review
from app.chat.schemas import ConversationOut, MessageOut, SendMessageIn, SendMessageOut
from app.core.db import get_async_session, get_session_maker
from app.memory import store as memory_store
from app.models import Message, User
from app.observability.context import get_request_id, new_request_id
from app.observability.store import Outcome, build_trace, save_trace
from app.observability.tracer import GraphTracer

log = logging.getLogger(__name__)

ANSWER_TIMEOUT_SECONDS = 60

router = APIRouter(tags=["chat"])


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(
    user: User = Depends(current_active_user), session: AsyncSession = Depends(get_async_session)
):
    """The user's conversations, most recently active first."""
    return await store.list_conversations(session, user.id)


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
async def list_messages(
    conversation_id: uuid.UUID,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    """All messages of one conversation, oldest first. 404 if it isn't the user's."""
    if await store.get_owned_conversation(session, user.id, conversation_id) is None:
        raise _not_found()
    messages = await store.list_messages(session, conversation_id)
    ratings = await store.my_ratings(session, user.id, [m.id for m in messages if m.role == "assistant"])
    return [MessageOut.model_validate(m).model_copy(update={"feedback": ratings.get(m.id)}) for m in messages]


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: uuid.UUID,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    conversation = await store.get_owned_conversation(session, user.id, conversation_id)
    if conversation is None:
        raise _not_found()
    await store.delete_conversation(session, conversation)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/chat/messages", response_model=SendMessageOut)
async def send_message(
    body: SendMessageIn,
    background_tasks: BackgroundTasks,
    user: User = Depends(current_active_user),
    sessions: async_sessionmaker[AsyncSession] = Depends(get_session_maker),
):
    """Save the question, run the AI graph, save the answer (and the child's age, if the parent gave it).

    SQLite allows one writer at a time, so no session stays open while the model is thinking:
    (1) short session: save the question, (2) no session: run the graph, (3) short session: save the answer.
    If the graph fails, the question is removed again, so the user can simply retry.
    After the response, a background task updates the summary of the messages outside the history window.
    """
    # (1) save the question; read the history first so the new question isn't in it
    async with sessions() as session:
        if body.conversation_id is None:
            conversation = store.new_conversation(session, user.id, body.content)
            history: list[dict] = []
            created = True
        else:
            conversation = await store.get_owned_conversation(session, user.id, body.conversation_id)
            if conversation is None:
                raise _not_found()
            history = await store.recent_history(session, conversation.id)
            created = False
        user_message = store.add_message(session, conversation, "user", body.content)
        # the child's age remembered from earlier conversations (None = nothing usable)
        saved_facts = await memory_store.get_facts(session, user.id)
        # summary of the older messages not in `history` (refreshed after each answer, app/chat/summaries.py)
        summary = conversation.summary
        await session.commit()

    # (2) run the graph without holding a database session; the tracer records every step (no user text)
    tracer = GraphTracer()
    request_id = get_request_id() or new_request_id()

    async def save_failed_trace(outcome: Outcome, error_code: str | None) -> None:
        # the question was removed again, and with it the conversation if this request created it
        trace = build_trace(
            tracer.finish(),
            None,
            request_id=request_id,
            user_id=user.id,
            conversation_id=None if created else conversation.id,
            message_id=None,
            outcome=outcome,
            error_code=error_code,
        )
        await save_trace(sessions, trace)

    try:
        result = await asyncio.wait_for(
            graph.ainvoke(
                {
                    "question": body.content,
                    "history": history,
                    "language": body.language,
                    "saved_facts": saved_facts,
                    "summary": summary,
                },
                config={"callbacks": [tracer], "run_name": "chat"},
            ),
            timeout=ANSWER_TIMEOUT_SECONDS,
        )
    except asyncio.CancelledError:
        # the request was cancelled (e.g. server shutdown / client gone): don't keep a question without answer
        log.info("Answer cancelled; question not saved")
        await _undo_question(sessions, user.id, conversation.id, user_message.id, created)
        await save_failed_trace("cancelled", None)
        raise
    except Exception as exc:
        await _undo_question(sessions, user.id, conversation.id, user_message.id, created)
        if isinstance(exc, TimeoutError):
            log.warning("Answer took longer than %ss; question not saved", ANSWER_TIMEOUT_SECONDS)
            await save_failed_trace("timeout", "llm_timeout")
            raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, detail="llm_timeout") from exc
        if "AccessDenied" in type(exc).__name__ or "AccessDenied" in str(exc):
            log.error(
                "Bedrock AccessDenied: check BEDROCK_MODEL_ID, AWS_REGION, model access in the Bedrock "
                "console and the IAM permissions (bedrock:InvokeModel / InvokeModelWithResponseStream)."
            )
        else:
            log.exception("The AI graph failed; question not saved")
        await save_failed_trace("error", "llm_unavailable")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="llm_unavailable") from exc

    # (3) save the answer
    async with sessions() as session:
        conversation = await store.get_owned_conversation(session, user.id, conversation.id)
        if conversation is None:  # deleted in another tab while the model was answering
            raise _not_found()
        flags = list(dict.fromkeys(result.get("review_flags") or []))  # deduplicated, order kept
        assistant_message = store.add_message(
            session,
            conversation,
            "assistant",
            result.get("answer", ""),
            status=result.get("status") or "answered",
            citations=result.get("citations") or [],
            referral=result.get("referral"),
            collection=result.get("collection"),
            analysis=result.get("analysis"),
            confidence=compute_confidence(result),
            asked_fact=result.get("asked_fact"),
            quick_replies=result.get("quick_replies"),
            review_flags=flags,
            needs_review=needs_review(flags),
        )
        # the parent asked in the chat to forget the age, or just answered the age question
        if result.get("forget_memory"):
            await memory_store.clear_memory(session, user.id)
        elif remembered := memory_facts(result.get("fact_reply")):
            await memory_store.save_child_age(session, user.id, remembered)
        await session.commit()
    if flags:
        log.info("Answer saved with review flags %s", flags)
    trace = build_trace(
        tracer.finish(),
        result,
        request_id=request_id,
        user_id=user.id,
        conversation_id=conversation.id,
        message_id=assistant_message.id,
        outcome="ok",
    )
    log.info(
        "Answered in %sms: path=%s llm_calls=%s tokens=%s/%s cost_usd=%s",
        trace.duration_ms,
        ">".join(trace.path),
        trace.llm_calls,
        trace.input_tokens,
        trace.output_tokens,
        trace.cost_usd,
    )
    await save_trace(sessions, trace)
    background_tasks.add_task(summaries.refresh_summary, sessions, user.id, conversation.id)

    return SendMessageOut(
        conversation=ConversationOut.model_validate(conversation),
        user_message=MessageOut.model_validate(user_message),
        assistant_message=MessageOut.model_validate(assistant_message),
    )


async def _undo_question(
    sessions: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    created: bool,
) -> None:
    """Remove the question saved in step (1), and the conversation too if this request created it."""
    async with sessions() as session:
        conversation = await store.get_owned_conversation(session, user_id, conversation_id)
        if conversation is None:
            return
        if created:
            await store.delete_conversation(session, conversation)
        else:
            message = await session.get(Message, message_id)
            if message is not None:
                await session.delete(message)
        await session.commit()
