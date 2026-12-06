"""Context budget (app/chat/ai/budget.py): how much history fits in one model call. Never calls AWS."""

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.chat.ai.budget import estimate_tokens, fit_history, message_tokens
from app.chat.ai.nodes import answer as answer_node
from app.core.settings import Settings
from tests.conftest import run_graph

QUESTION = "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"


def _turn(role: str, chars: int, letter: str = "ա") -> dict:
    return {"role": role, "content": letter * chars}


def test_estimate_is_above_the_measured_armenian_count() -> None:
    # a real answer: 1,025 Armenian letters + 287 other characters = 878 Bedrock tokens
    text = "ա" * 1025 + " " * 287
    assert 878 <= estimate_tokens(text) <= 1000


def test_english_is_cheaper_than_armenian() -> None:
    assert estimate_tokens("a" * 1000) < estimate_tokens("ա" * 1000)


def test_fit_history_keeps_the_newest_contiguous_turns() -> None:
    history = [_turn("user", 100), _turn("assistant", 1000), _turn("user", 100), _turn("assistant", 100)]
    budget = sum(message_tokens(t) for t in history[2:]) + 10
    assert fit_history(history, budget) == history[2:]
    # the long message stops the walk: no older message is kept after a gap
    assert fit_history(history, budget + message_tokens(history[0])) == history[2:]
    assert fit_history(history, 10**6) == history
    assert fit_history(history, 0) == []
    assert fit_history([], 100) == []


def test_default_budget() -> None:
    assert Settings(secret_key="x" * 32).llm_context_budget == 12000


class SpyLLM:
    def __init__(self) -> None:
        self.messages: list = []

    async def ainvoke(self, messages):
        self.messages = messages
        return AIMessage(content="Պառկեցրեք նույն ժամին [1]")


async def test_answer_drops_oldest_history_over_the_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = SpyLLM()
    monkeypatch.setattr(answer_node, "get_llm", lambda: spy)
    settings = Settings(secret_key="x" * 32, llm_context_budget=4000)
    monkeypatch.setattr(answer_node, "get_settings", lambda: settings)
    # 6 turns of ~1,600 tokens each: far more than what is left of 4000 after prompt + passages
    history = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"{i} " + "ա" * 2000} for i in range(6)
    ]
    _, final = await run_graph({"question": QUESTION, "language": "hy", "history": history})
    assert final["answer"]
    sent = [m for m in spy.messages[1:-1] if isinstance(m, (HumanMessage, AIMessage))]
    assert 0 < len(sent) < len(history)
    assert sent[-1].content == history[-1]["content"]  # the newest turn is always the one kept


async def test_short_history_is_sent_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = SpyLLM()
    monkeypatch.setattr(answer_node, "get_llm", lambda: spy)
    history = [{"role": "user", "content": "Բարև"}, {"role": "assistant", "content": "Բարև, ինչո՞վ օգնեմ"}]
    await run_graph({"question": QUESTION, "language": "hy", "history": history})
    assert [m.content for m in spy.messages[1:-1]] == [t["content"] for t in history]


# ---------- current sources win over earlier replies ----------


def test_strip_markers() -> None:
    from app.chat.ai.nodes.answer import strip_markers

    assert strip_markers("Նույն ժամին [1]։ Հանգիստ [2][3]. Եվ [1, 2] վերջ") == "Նույն ժամին։ Հանգիստ. Եվ վերջ"


async def test_earlier_answers_lose_markers_and_are_marked_as_not_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.chat.ai.nodes.answer import EARLIER_REPLIES_NOTE

    spy = SpyLLM()
    monkeypatch.setattr(answer_node, "get_llm", lambda: spy)
    history = [
        {"role": "user", "content": "Քանի՞ ժամ քնի 3 տարեկանը"},
        {"role": "assistant", "content": "Բավական է 6 ժամ [1]։"},
    ]
    await run_graph({"question": QUESTION, "language": "hy", "history": history})
    system, old_question, old_answer, last = spy.messages
    assert "Earlier assistant replies in this conversation are NOT sources" in system.content
    assert old_answer.content == "Բավական է 6 ժամ։"  # its [1] pointed at an old passage
    assert last.content.startswith(EARLIER_REPLIES_NOTE)
    assert "Source passages:" in last.content


async def test_no_note_without_earlier_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = SpyLLM()
    monkeypatch.setattr(answer_node, "get_llm", lambda: spy)
    await run_graph({"question": QUESTION, "language": "hy"})
    assert spy.messages[-1].content.startswith("Source passages:")
