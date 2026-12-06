"""LLM_MAX_TOKENS: room kept for one chat-model reply, and the flag for a cut-off reply. Never calls AWS."""

import pytest
from langchain_core.messages import AIMessage

from app.chat.ai.llm import hit_token_limit
from app.chat.ai.nodes import answer as answer_node
from app.core.settings import Settings
from tests.conftest import run_graph

QUESTION = "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"


class StoppingLLM:
    """Replies with a cited answer and the given Bedrock stop reason."""

    def __init__(self, stop_reason: str) -> None:
        self.stop_reason = stop_reason

    async def ainvoke(self, messages):
        return AIMessage(
            content="Պառկեցրեք նույն ժամին [1]", response_metadata={"stopReason": self.stop_reason}
        )


def test_default_and_bounds() -> None:
    assert Settings(secret_key="x" * 32).llm_max_tokens == 2000
    with pytest.raises(ValueError):
        Settings(secret_key="x" * 32, llm_max_tokens=10)


def test_bedrock_model_gets_max_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.chat.ai import llm

    settings = Settings(
        secret_key="x" * 32, llm_provider="bedrock", bedrock_model_id="test-model", aws_region="eu-central-1"
    )
    monkeypatch.setattr(llm, "get_settings", lambda: settings)
    llm.get_llm.cache_clear()
    try:
        assert llm.get_llm().max_tokens == 2000
    finally:
        llm.get_llm.cache_clear()


def test_hit_token_limit() -> None:
    assert hit_token_limit(AIMessage(content="", response_metadata={"stopReason": "max_tokens"}))
    assert hit_token_limit(AIMessage(content="", response_metadata={"stop_reason": "max_tokens"}))
    assert not hit_token_limit(AIMessage(content="", response_metadata={"stopReason": "end_turn"}))
    assert not hit_token_limit(AIMessage(content=""))


async def test_cut_off_answer_is_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(answer_node, "get_llm", lambda: StoppingLLM("max_tokens"))
    _, final = await run_graph({"question": QUESTION, "language": "hy"})
    assert final["answer"].startswith("Պառկեցրեք")  # the user still gets the answer
    assert "answer_truncated" in final["review_flags"]


async def test_complete_answer_is_not_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(answer_node, "get_llm", lambda: StoppingLLM("end_turn"))
    _, final = await run_graph({"question": QUESTION, "language": "hy"})
    assert "answer_truncated" not in final["review_flags"]
