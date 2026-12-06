"""Running summary of the messages outside the history window. Fake providers only, never calls AWS."""

import uuid

import pytest
from httpx import AsyncClient
from langchain_core.messages import AIMessage
from sqlalchemy import select

from app.chat import store, summaries
from app.chat.ai import summary as summary_module
from app.chat.ai.nodes import analyze as analyze_node
from app.chat.ai.nodes import answer as answer_node
from app.chat.ai.summary import MAX_SUMMARY_CHARS, fake_summarize, summarize
from app.models import Conversation
from tests.conftest import send_message

FIRST = "Տղաս 2 տարեկան է և գիշերը շատ է արթնանում, ինչպե՞ս օգնել նրան քնել"


def _question(i: int) -> str:
    return f"Ինչպե՞ս օգնել 2 տարեկան երեխային քնել, հարց {i}"


class SpyLLM:
    def __init__(self) -> None:
        self.system = ""

    async def ainvoke(self, messages):
        self.system = messages[0].content
        return AIMessage(content="Պառկեցրեք նույն ժամին [1]")


async def _conversation(session_maker) -> Conversation:
    async with session_maker() as s:
        return (await s.execute(select(Conversation))).scalar_one()


async def _chat(client: AsyncClient, turns: int) -> str:
    """FIRST, then turns-1 more questions in the same conversation; returns its id."""
    res = await send_message(client, FIRST)
    conversation_id = res.json()["conversation"]["id"]
    for i in range(1, turns):
        res = await send_message(client, _question(i), conversation_id)
        assert res.status_code == 200, res.text
    return conversation_id


# ---------- the summarizer ----------


async def test_nothing_new_keeps_the_previous_summary() -> None:
    assert await summarize("- old", []) == "- old"
    assert await summarize(None, []) == ""


def test_fake_summary_keeps_parent_messages_and_is_capped() -> None:
    text = fake_summarize(
        "- earlier", [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a"}]
    )
    assert text == "- earlier\n- The parent said: q1"
    long = fake_summarize(None, [{"role": "user", "content": "ա" * 300}] * 20)
    assert len(long) <= MAX_SUMMARY_CHARS


# ---------- refreshed after answers ----------


async def test_short_conversation_has_no_summary(user_client: AsyncClient, session_maker) -> None:
    await _chat(user_client, 5)  # 10 messages: all fit in the history window
    conversation = await _conversation(session_maker)
    assert conversation.summary is None and conversation.summary_count == 0


async def test_messages_outside_the_window_are_summarized(user_client: AsyncClient, session_maker) -> None:
    await _chat(user_client, 6)  # 12 messages: the oldest 2 are outside the window
    conversation = await _conversation(session_maker)
    assert conversation.summary_count == 2
    assert FIRST in conversation.summary
    await _chat_more(user_client, conversation.id, 1)
    conversation = await _conversation(session_maker)
    assert conversation.summary_count == 4  # grows by one question + answer per turn
    assert FIRST in conversation.summary and _question(1) in conversation.summary


async def _chat_more(client: AsyncClient, conversation_id: uuid.UUID, turns: int) -> None:
    for i in range(turns):
        res = await send_message(client, _question(100 + i), str(conversation_id))
        assert res.status_code == 200, res.text


async def test_answer_and_analysis_get_the_summary(
    user_client: AsyncClient, session_maker, monkeypatch: pytest.MonkeyPatch
) -> None:
    conversation_id = await _chat(user_client, 6)
    spy = SpyLLM()
    monkeypatch.setattr(answer_node, "get_llm", lambda: spy)
    seen: list[list[dict]] = []
    original = analyze_node.analyze_situation

    async def spy_analyze(question, history, language):
        seen.append(history)
        return await original(question, history, language)

    monkeypatch.setattr(analyze_node, "analyze_situation", spy_analyze)
    res = await send_message(user_client, _question(50), conversation_id)
    assert res.status_code == 200
    assert answer_node.SUMMARY_HEADING in spy.system and FIRST in spy.system
    assert seen and seen[0][0]["role"] == "summary" and FIRST in seen[0][0]["content"]


async def test_failed_summary_keeps_the_old_one(
    user_client: AsyncClient, session_maker, monkeypatch: pytest.MonkeyPatch
) -> None:
    conversation_id = await _chat(user_client, 6)
    before = await _conversation(session_maker)

    async def broken(previous, messages):
        raise RuntimeError("model down")

    monkeypatch.setattr(summaries, "summarize", broken)
    res = await send_message(user_client, _question(60), conversation_id)
    assert res.status_code == 200  # the user still gets the answer
    after = await _conversation(session_maker)
    assert (after.summary, after.summary_count) == (before.summary, before.summary_count)


async def test_refresh_ignores_another_users_conversation(user_client: AsyncClient, session_maker) -> None:
    await _chat(user_client, 6)
    conversation = await _conversation(session_maker)
    async with session_maker() as s:
        count = await store.count_messages(s, conversation.id)
    assert count == 12
    await summaries.refresh_summary(session_maker, uuid.uuid4(), conversation.id)  # not the owner
    assert (await _conversation(session_maker)).summary_count == conversation.summary_count


def test_summary_prompt_has_a_version() -> None:
    from app.chat.ai.prompt_files import prompt_version

    assert prompt_version(summary_module.PROMPT_FILE) == "v2"
