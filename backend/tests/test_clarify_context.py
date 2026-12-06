"""The clarify node sees the recent conversation and never sends the same fixed text twice. No AWS."""

import pytest
from langchain_core.messages import AIMessage

from app.chat.ai.nodes import clarify as clarify_node
from app.chat.ai.nodes.clarify import FAKE, FAKE_AGAIN, clarify, fixed_text
from app.core.settings import Settings


def test_fixed_text_changes_when_it_was_just_sent() -> None:
    assert fixed_text("hy", []) == FAKE["hy"]
    assert fixed_text("hy", [{"role": "assistant", "content": FAKE["hy"]}]) == FAKE_AGAIN["hy"]
    assert fixed_text("en", [{"role": "assistant", "content": "Something else"}]) == FAKE["en"]


async def test_fake_provider_does_not_repeat_itself() -> None:
    history = [{"role": "user", "content": "Օգնիր"}, {"role": "assistant", "content": FAKE["hy"]}]
    result = await clarify({"question": "Խնդիր ունեմ", "language": "hy", "history": history})
    assert result["answer"] == FAKE_AGAIN["hy"]


class SpyLLM:
    def __init__(self, error: Exception | None = None) -> None:
        self.messages: list = []
        self.error = error

    async def ainvoke(self, messages):
        self.messages = messages
        if self.error:
            raise self.error
        return AIMessage(content="Ի՞նչ եք ուզում իմանալ զայրույթի պոռթկումների մասին")


def _bedrock(monkeypatch: pytest.MonkeyPatch, spy: SpyLLM) -> None:
    settings = Settings(
        secret_key="x" * 32, llm_provider="bedrock", bedrock_model_id="m", aws_region="eu-central-1"
    )
    monkeypatch.setattr(clarify_node, "get_settings", lambda: settings)
    monkeypatch.setattr(clarify_node, "get_llm", lambda: spy)


async def test_model_sees_the_recent_conversation(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = SpyLLM()
    _bedrock(monkeypatch, spy)
    history = [{"role": "user", "content": f"հաղորդագրություն {i}"} for i in range(6)]
    await clarify({"question": "Խնդիր ունեմ", "language": "hy", "history": history})
    user_text = spy.messages[1].content
    assert "Conversation so far" in user_text and user_text.endswith("Խնդիր ունեմ")
    assert "հաղորդագրություն 5" in user_text and "հաղորդագրություն 1" not in user_text  # last 4 only


async def test_no_history_sends_only_the_message(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = SpyLLM()
    _bedrock(monkeypatch, spy)
    await clarify({"question": "Օգնիր", "language": "hy"})
    assert spy.messages[1].content == "Օգնիր"


async def test_model_error_after_fixed_text_uses_the_other_one(monkeypatch: pytest.MonkeyPatch) -> None:
    _bedrock(monkeypatch, SpyLLM(error=RuntimeError("ThrottlingException")))
    history = [{"role": "assistant", "content": FAKE["hy"]}]
    result = await clarify({"question": "Խնդիր ունեմ", "language": "hy", "history": history})
    assert result["answer"] == FAKE_AGAIN["hy"]
