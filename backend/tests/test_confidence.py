"""Confidence is computed in code from the graph result (app/chat/ai/confidence.py). Fake providers only."""

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import select

from app.chat.ai.confidence import compute_confidence
from app.chat.ai.nodes import answer as answer_node
from app.models import Message
from tests.conftest import run_graph, send_message

AGE_SLEEP = "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"


def _passage(pid: str, score: float) -> dict:
    return {"id": pid, "score": score, "text": "t", "source_title": "S", "collection": "parenting"}


def _answer_state(scores: list[float], cited: list[str], flags: list[str] | None = None) -> dict:
    return {
        "status": "answered",
        "guard": {"decision": "allow"},
        "route": {"intent": "question"},
        "passages": [_passage(f"p{i}", s) for i, s in enumerate(scores, start=1)],
        "citations": [{"id": c} for c in cited],
        "review_flags": flags or [],
    }


# RETRIEVE_MIN_SCORE defaults to 0.3: high needs a cited score >= 0.5, weak is < 0.45
@pytest.mark.parametrize(
    ("scores", "cited", "flags", "expected"),
    [
        ([0.82, 0.74], ["p1", "p2"], [], "high"),
        ([0.82, 0.74], ["p1"], [], "medium"),  # one cited passage
        ([0.48, 0.47], ["p1", "p2"], [], "medium"),  # only moderate scores
        ([0.82, 0.40], ["p2"], [], "low"),  # only the weak passage was cited
        ([0.82, 0.74], [], [], "low"),  # passages given, none cited
        ([0.82, 0.74], ["p1", "p2"], ["router_low_confidence"], "low"),
    ],
)
def test_answer_confidence(scores, cited, flags, expected) -> None:
    assert compute_confidence(_answer_state(scores, cited, flags)) == expected


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ({"status": "refused", "route": {"intent": "question"}, "passages": []}, "none"),  # not covered
        ({"status": "blocked", "guard": {"decision": "block"}}, "none"),
        ({"status": "answered", "route": {"intent": "off_topic"}, "passages": []}, "none"),
        ({"status": "answered", "guard": {"decision": "emergency"}}, None),
        ({"status": "answered", "route": {"intent": "small_talk"}}, None),
        ({"status": "answered", "route": {"intent": "unclear"}}, None),
        ({"status": "answered", "route": {"intent": "question"}, "asked_fact": "child_age"}, None),
    ],
)
def test_other_paths(state: dict, expected) -> None:
    assert compute_confidence(state) == expected


async def test_graph_answer_has_high_confidence() -> None:
    _, final = await run_graph({"question": AGE_SLEEP, "language": "hy"})
    assert final["confidence"] == "high"  # fake passages 0.82 / 0.74, both cited by the fake answer


async def test_graph_uncited_answer_is_low(monkeypatch: pytest.MonkeyPatch) -> None:
    class NoCite:
        async def ainvoke(self, messages):
            return AIMessage(content="Պատասխան առանց աղբյուրի։")

    monkeypatch.setattr(answer_node, "get_llm", lambda: NoCite())
    _, final = await run_graph({"question": AGE_SLEEP, "language": "hy"})
    assert final["confidence"] == "low"


async def test_api_returns_the_new_fields(user_client, session_maker) -> None:
    res = await send_message(user_client, "Ինչպե՞ս օգնել երեխային քնել")
    asked = res.json()["assistantMessage"]
    assert asked["askedFact"] == "child_age"
    assert asked["quickReplies"] == ["0–1", "1–3", "3–6", "6–12", "12–18"]
    assert asked["confidence"] is None
    conversation_id = res.json()["conversation"]["id"]

    res = await send_message(user_client, "1–3", conversation_id)
    answer = res.json()["assistantMessage"]
    assert answer["confidence"] == "high"
    assert answer["analysis"]["age_group"] == "toddler"
    assert answer["askedFact"] is None and answer["quickReplies"] is None

    # the same fields come back when the conversation is loaded again
    res = await user_client.get(f"/api/conversations/{conversation_id}/messages")
    saved = [m for m in res.json() if m["role"] == "assistant"]
    assert [m["confidence"] for m in saved] == [None, "high"]
    assert saved[0]["quickReplies"] and saved[1]["analysis"]["age_group"] == "toddler"
    async with session_maker() as s:
        rows = list(await s.scalars(select(Message).where(Message.role == "assistant")))
    assert {r.confidence for r in rows} == {None, "high"}


async def test_not_covered_and_greeting_via_api(user_client) -> None:
    res = await send_message(user_client, "Ո՞րն է Ֆրանսիայի մայրաքաղաքը")
    assert res.json()["assistantMessage"]["confidence"] == "none"
    res = await send_message(user_client, "Բարև")
    assert res.json()["assistantMessage"]["confidence"] is None
    assert res.json()["assistantMessage"]["analysis"] is None
