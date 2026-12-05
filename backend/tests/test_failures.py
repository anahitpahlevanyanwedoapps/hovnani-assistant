"""Failure handling: every AWS-backed step is made to fail (monkeypatched, never real AWS) and the chat must
keep working, flag the result, or fail cleanly without leaving half-saved data."""

import asyncio

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.nodes import answer as answer_node
from app.ai.nodes import emergency as emergency_node
from app.ai.nodes import guardrails as guardrails_node
from app.ai.nodes import output_check as output_check_node
from app.ai.nodes import route as route_node
from app.ai.nodes.not_covered import NOT_FOUND
from app.chat import router as chat_router
from app.core.settings import get_settings
from app.knowledge import kb
from app.models import Conversation, Message
from tests.conftest import FakeLLM, count_rows, run_graph, send_message

SLEEP_QUESTION = "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"  # fake router -> parenting, fake KB -> 2 passages


async def _raise(*_args, **_kwargs):
    raise RuntimeError("AWS is down")


def _raise_sync(*_args, **_kwargs):
    raise RuntimeError("AWS is down")


# ---------- graph steps fail: the user still gets an answer, the result is flagged ----------


async def test_input_guardrail_error_allows_the_question(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(guardrails_node, "apply_guardrail", _raise)
    visited, final = await run_graph({"question": SLEEP_QUESTION, "language": "hy"})
    assert final["guard"] == {"decision": "allow", "reason": "guardrail_error", "filters": []}
    assert visited == ["guardrails", "route", "analyze", "retrieve", "answer", "output_check"]  # fail-open
    assert final["status"] == "answered"
    assert final["review_flags"] == ["guardrail_error"]


async def test_input_guardrail_timeout_allows_the_question(monkeypatch: pytest.MonkeyPatch) -> None:
    async def timeout(*_args):
        raise TimeoutError

    monkeypatch.setattr(guardrails_node, "apply_guardrail", timeout)
    _, final = await run_graph({"question": SLEEP_QUESTION, "language": "hy"})
    assert final["status"] == "answered"
    assert final["review_flags"] == ["guardrail_error"]


async def test_emergency_check_error_continues_normally(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(emergency_node, "keyword_check", _raise_sync)
    visited, final = await run_graph({"question": SLEEP_QUESTION, "language": "hy"})
    assert final["guard"]["decision"] == "allow"
    assert visited == ["guardrails", "route", "analyze", "retrieve", "answer", "output_check"]
    assert final["status"] == "answered"
    assert final["review_flags"] == ["emergency_check_error"]


async def test_emergency_check_error_with_llm_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "emergency_provider", "llm")
    monkeypatch.setattr(emergency_node, "_llm_check", _raise)
    # the keyword backstop decides, and the failure is reported
    assert await emergency_node.check_emergency("My child is not breathing", []) == (True, True)
    assert await emergency_node.check_emergency("How do I help my 2-year-old sleep?", []) == (False, True)


async def test_both_guard_checks_failing_gives_both_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(emergency_node, "keyword_check", _raise_sync)
    monkeypatch.setattr(guardrails_node, "apply_guardrail", _raise)
    _, final = await run_graph({"question": SLEEP_QUESTION, "language": "hy"})
    assert final["review_flags"] == ["emergency_check_error", "guardrail_error"]


async def test_router_error_uses_keyword_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "router_provider", "llm")
    monkeypatch.setattr(route_node, "_llm_route", _raise)
    visited, final = await run_graph({"question": SLEEP_QUESTION, "language": "hy"})
    assert final["collection"] == "parenting"  # what the keyword router picks
    assert visited == ["guardrails", "route", "analyze", "retrieve", "answer", "output_check"]
    assert final["status"] == "answered"
    assert final["review_flags"] == ["router_fallback"]


async def test_router_low_confidence_is_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "router_min_confidence", 0.5)  # fake "child" route has 0.6 < 0.7
    _, final = await run_graph({"question": "Երեխաս ամբողջ օրը լաց է լինում", "language": "hy"})
    assert final["route"]["confidence"] == 0.6
    assert "router_low_confidence" in final["review_flags"]


async def test_knowledge_base_error_is_not_covered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(kb, "_fake_search", _raise_sync)
    llm = FakeLLM("must not be called")
    monkeypatch.setattr(answer_node, "get_llm", lambda: llm)
    visited, final = await run_graph({"question": SLEEP_QUESTION, "language": "hy"})
    assert visited == ["guardrails", "route", "analyze", "retrieve", "not_covered"]
    assert final["status"] == "refused"
    assert final["answer"].startswith(NOT_FOUND["hy"])
    assert final["review_flags"] == ["retrieval_error", "not_covered"]
    assert llm.calls == 0


async def test_weak_passages_are_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    weak = [dict(p, score=0.35) for p in kb._FAKE_PARENTING]  # >= min 0.3, but < 0.3 + 0.15
    monkeypatch.setattr(kb, "_fake_search", lambda collection: [dict(p) for p in weak])
    _, final = await run_graph({"question": SLEEP_QUESTION, "language": "hy"})
    assert final["status"] == "answered"
    assert final["review_flags"] == ["retrieval_weak"]


async def test_output_guardrail_error_keeps_the_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(output_check_node, "apply_guardrail", _raise)
    _, final = await run_graph({"question": SLEEP_QUESTION, "language": "hy"})
    assert final["status"] == "answered"
    assert len(final["citations"]) == 2
    assert final["review_flags"] == ["output_guardrail_error"]


async def test_converse_model_error_uses_fixed_text(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.ai.nodes import converse as converse_node

    monkeypatch.setattr(get_settings(), "llm_provider", "bedrock")  # only this node's code path; LLM is faked
    monkeypatch.setattr(converse_node, "get_llm", lambda: FakeLLM(error=RuntimeError("throttled")))
    update = await converse_node.converse(
        {"question": "Բարև", "language": "hy", "route": {"intent": "small_talk"}}
    )
    assert update["answer"] == converse_node.FAKE["small_talk"]["hy"].format(
        topics=converse_node.topics_text("hy")
    )
    assert update["status"] == "answered"


# ---------- the whole answer fails: clean HTTP error, nothing half-saved ----------


async def test_answer_timeout_is_504_and_question_removed(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    conv_id = (await send_message(user_client, SLEEP_QUESTION)).json()["conversation"]["id"]

    class SlowLLM:
        async def ainvoke(self, _messages):
            await asyncio.sleep(5)

    monkeypatch.setattr(answer_node, "get_llm", lambda: SlowLLM())
    monkeypatch.setattr(chat_router, "ANSWER_TIMEOUT_SECONDS", 0.2)  # the real asyncio.wait_for, just shorter

    res = await send_message(user_client, SLEEP_QUESTION, conv_id)  # existing conversation
    assert res.status_code == 504
    assert res.json() == {"detail": "llm_timeout"}
    res = await send_message(user_client, SLEEP_QUESTION)  # new conversation
    assert res.status_code == 504

    assert await count_rows(session_maker, Conversation) == 1  # the new one was removed again
    assert await count_rows(session_maker, Message) == 2  # only the first question + answer
    msgs = (await user_client.get(f"/api/conversations/{conv_id}/messages")).json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]


async def test_answer_model_access_denied_is_503_and_question_removed(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    conv_id = (await send_message(user_client, SLEEP_QUESTION)).json()["conversation"]["id"]

    class AccessDeniedException(Exception):  # the name botocore uses
        pass

    monkeypatch.setattr(
        answer_node, "get_llm", lambda: FakeLLM(error=AccessDeniedException("no access to the model"))
    )
    res = await send_message(user_client, SLEEP_QUESTION, conv_id)
    assert res.status_code == 503
    assert res.json() == {"detail": "llm_unavailable"}
    res = await send_message(user_client, SLEEP_QUESTION)
    assert res.status_code == 503

    assert await count_rows(session_maker, Conversation) == 1
    assert await count_rows(session_maker, Message) == 2


async def test_any_other_model_error_is_503(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(answer_node, "get_llm", lambda: FakeLLM(error=ValueError("bad response")))
    res = await send_message(user_client, SLEEP_QUESTION)
    assert res.status_code == 503
    assert res.json() == {"detail": "llm_unavailable"}
    assert await count_rows(session_maker, Message) == 0


async def test_retry_after_failure_works(user_client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as mp:
        mp.setattr(answer_node, "get_llm", lambda: FakeLLM(error=RuntimeError("down")))
        assert (await send_message(user_client, SLEEP_QUESTION)).status_code == 503
    res = await send_message(user_client, SLEEP_QUESTION)  # model is back
    assert res.status_code == 200
    assert res.json()["assistantMessage"]["status"] == "answered"
