"""Asking once for a missing key fact (child age / grade), with the fake providers. Never calls AWS."""

import pytest
from sqlalchemy import select

from app.chat.ai.facts import QUESTIONS, QUICK_REPLIES, parse_fact_reply, resolve_fact_reply
from app.chat.ai.nodes import analyze as analyze_node
from app.chat.ai.nodes.analyze import SituationAnalysis
from app.knowledge.collections import load_collections
from app.models import Message
from tests.conftest import forbid_answer_model, run_graph, send_message

SLEEP_HY = "Ինչպե՞ս օգնել երեխային քնել"
ASKED_AGE = {"role": "assistant", "content": QUESTIONS["child_age"]["hy"], "asked_fact": "child_age"}


def test_collections_have_required_facts() -> None:
    by_slug = {c.slug: c for c in load_collections()}
    assert by_slug["parenting"].required_facts == ["child_age"]
    assert by_slug["school"].required_facts == ["grade"]


def test_unknown_required_fact_is_rejected() -> None:
    from pydantic import ValidationError

    from app.knowledge.collections import Collection

    with pytest.raises(ValidationError):
        Collection(
            slug="x", name_hy="x", name_en="x", description="x", examples=["x"], required_facts=["city"]
        )


async def test_sleep_question_without_age_asks_for_it(monkeypatch: pytest.MonkeyPatch) -> None:
    forbid_answer_model(monkeypatch)
    visited, final = await run_graph({"question": SLEEP_HY, "language": "hy"})
    assert visited == ["guardrails", "route", "analyze", "clarify_fact"]  # no Knowledge Base search
    assert final["status"] == "answered"
    assert final["answer"] == QUESTIONS["child_age"]["hy"]
    assert final["asked_fact"] == "child_age"
    assert final["quick_replies"] == ["0–1", "1–3", "3–6", "6–12", "12–18"]
    assert final["passages"] == [] and final["citations"] == []
    assert "asked_for_info" in final["review_flags"]


async def test_age_question_follows_language() -> None:
    _, final = await run_graph({"question": "How do I help my child sleep?", "language": "en"})
    assert final["answer"] == QUESTIONS["child_age"]["en"]


async def test_same_question_with_age_is_answered() -> None:
    visited, final = await run_graph({"question": "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել", "language": "hy"})
    assert "clarify_fact" not in visited
    assert visited[-4:] == ["retrieve", "rerank", "answer", "output_check"]
    assert final["citations"]
    assert final.get("asked_fact") is None


@pytest.mark.parametrize("reply", ["1–3", "1-3", " 1 - 3 "])
async def test_quick_reply_answers_the_original_question(reply: str) -> None:
    history = [{"role": "user", "content": SLEEP_HY}, ASKED_AGE]
    visited, final = await run_graph({"question": reply, "language": "hy", "history": history})
    assert "clarify_fact" not in visited
    assert visited == ["guardrails", "route", "analyze", "retrieve", "rerank", "answer", "output_check"]
    assert final["question"] == SLEEP_HY  # the previous question is answered
    assert final["collection"] == "parenting"
    assert final["analysis"]["age_group"] == "toddler"
    assert final["citations"]


async def test_numeric_age_reply_is_understood() -> None:
    history = [{"role": "user", "content": SLEEP_HY}, ASKED_AGE]
    _, final = await run_graph({"question": "4 տարեկան", "language": "hy", "history": history})
    assert final["analysis"]["child_age"] == 4.0
    assert final["analysis"]["age_group"] == "preschool"


async def test_general_question_without_age_is_answered() -> None:
    visited, final = await run_graph(
        {"question": "Երեխաս կծում է այլ երեխաներին, ի՞նչ անեմ", "language": "hy"}
    )
    assert final["analysis"]["age_dependent"] is False
    assert "clarify_fact" not in visited
    assert "answer" in visited


async def test_fact_is_asked_only_once() -> None:
    # the parent ignored the age question and asked again: answer now, don't ask a second time
    history = [{"role": "user", "content": SLEEP_HY}, ASKED_AGE]
    visited, final = await run_graph(
        {
            "question": "Երեխաս ամեն գիշեր արթնանում է, ինչպե՞ս օգնել նրան քնել",
            "language": "hy",
            "history": history,
        }
    )
    assert "clarify_fact" not in visited
    assert "answer" in visited
    assert final["question"] != SLEEP_HY  # a real new message is not replaced


async def test_emergency_without_age_never_asks(monkeypatch: pytest.MonkeyPatch) -> None:
    forbid_answer_model(monkeypatch)
    visited, final = await run_graph(
        {"question": "My child is not breathing and won't sleep", "language": "en"}
    )
    assert visited == ["guardrails", "emergency"]
    assert final.get("asked_fact") is None


async def test_analysis_error_never_asks(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*args):
        raise RuntimeError("down")

    monkeypatch.setattr(analyze_node, "analyze_situation", broken)
    visited, _ = await run_graph({"question": SLEEP_HY, "language": "hy"})
    assert "clarify_fact" not in visited


async def test_school_question_asks_for_grade(monkeypatch: pytest.MonkeyPatch) -> None:
    async def needs_grade(question, history, language):
        return SituationAnalysis(topic="homework", age_dependent=True, search_query=question)

    monkeypatch.setattr(analyze_node, "analyze_situation", needs_grade)
    question = "Որքա՞ն ժամանակ պետք է տնային աշխատանքը տևի"
    visited, final = await run_graph({"question": question, "language": "hy"})
    assert final["collection"] == "school"
    assert visited[-1] == "clarify_fact"
    assert final["asked_fact"] == "grade"
    assert final["quick_replies"] == QUICK_REPLIES["grade"]

    # the grade range reply answers the homework question without asking again
    history = [{"role": "user", "content": question}, {**ASKED_AGE, "asked_fact": "grade"}]
    visited, final = await run_graph({"question": "5–9", "language": "hy", "history": history})
    assert "clarify_fact" not in visited
    assert final["question"] == question
    assert "դասարան 5–9" in final["analysis"]["context"]


@pytest.mark.parametrize(
    ("fact", "text", "fields"),
    [
        ("child_age", "0–1", {"age_group": "baby", "context": ["0–1 տարեկան"]}),
        ("child_age", "3", {"child_age": 3.0}),
        ("child_age", "8 ամսական", {"child_age": 0.67}),
        ("child_age", "Ինչպե՞ս օգնել նրան քնել ամեն գիշեր", None),
        ("child_age", "45", None),
        ("grade", "7", {"grade": 7}),
        ("grade", "3-րդ դասարան", {"grade": 3}),
        ("grade", "10-12", {"context": ["դասարան 10–12"]}),
        ("grade", "15", None),
    ],
)
def test_parse_fact_reply(fact: str, text: str, fields: dict | None) -> None:
    assert parse_fact_reply(fact, text) == fields


def test_resolve_needs_an_asked_fact_right_before() -> None:
    assert resolve_fact_reply("1–3", [{"role": "user", "content": SLEEP_HY}]) is None
    history = [{"role": "user", "content": SLEEP_HY}, {"role": "assistant", "content": "answer"}]
    assert resolve_fact_reply("1–3", history) is None
    resolved = resolve_fact_reply("1–3", [{"role": "user", "content": SLEEP_HY}, ASKED_AGE])
    assert resolved is not None and resolved["question"] == SLEEP_HY


async def test_chat_api_asks_once_then_answers(user_client, session_maker) -> None:
    res = await send_message(user_client, SLEEP_HY)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["assistantMessage"]["content"] == QUESTIONS["child_age"]["hy"]
    conversation_id = body["conversation"]["id"]

    async with session_maker() as s:
        asked = (await s.scalars(select(Message).where(Message.role == "assistant"))).one()
    assert asked.asked_fact == "child_age"
    assert asked.quick_replies == QUICK_REPLIES["child_age"]
    assert asked.needs_review is False  # asked_for_info is informational

    res = await send_message(user_client, "1–3", conversation_id)
    assert res.status_code == 200, res.text
    answer = res.json()["assistantMessage"]
    assert answer["citations"]  # answered from the sources, not asked again
    async with session_maker() as s:
        latest = (await s.scalars(select(Message).order_by(Message.created_at.desc()))).first()
    assert latest.asked_fact is None and latest.quick_replies is None
