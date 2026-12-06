"""The `analyze` node (situation analysis), with the fake provider. Never calls AWS."""

import asyncio

import pytest

from app.chat.ai.nodes import analyze as analyze_node
from app.chat.ai.nodes.analyze import SituationAnalysis, age_group_for, fake_analyze
from tests.conftest import run_graph


@pytest.mark.parametrize(
    ("text", "age", "group"),
    [
        ("Իմ 3 տարեկան աղջիկը չի քնում", 3.0, "preschool"),
        ("My 2-year-old won't sleep", 2.0, "toddler"),
        ("He is 14 years and stays up late", 14.0, "teen"),
        ("8 ամսական երեխան գիշերը արթնանում է", 0.67, "baby"),
        ("How do I help my child sleep?", None, None),
    ],
)
def test_fake_extracts_age(text: str, age: float | None, group: str | None) -> None:
    result = fake_analyze(text, [])
    assert result.child_age == age
    assert result.age_group == group


@pytest.mark.parametrize(
    ("text", "grade"),
    [("Որդիս 3-րդ դասարանում է, տնայինը չի անում", 3), ("My son in grade 5 hates homework", 5)],
)
def test_fake_extracts_grade(text: str, grade: int) -> None:
    assert fake_analyze(text, []).grade == grade


def test_fake_uses_age_from_history() -> None:
    history = [{"role": "user", "content": "Աղջիկս 4 տարեկան է"}, {"role": "assistant", "content": "..."}]
    result = fake_analyze("Ինչպե՞ս օգնել նրան քնել", history)
    assert result.child_age == 4.0
    assert result.missing_info == []


def test_fake_age_dependent_and_missing_age() -> None:
    result = fake_analyze("Ինչպե՞ս օգնել երեխային քնել", [])
    assert result.age_dependent is True
    assert result.missing_info == ["child_age"]
    assert result.search_query == "Ինչպե՞ս օգնել երեխային քնել"

    general = fake_analyze("How do I talk to my child's teacher?", [])
    assert general.age_dependent is False
    assert general.missing_info == []


def test_model_trims_instead_of_failing() -> None:
    result = SituationAnalysis(
        child_age=99, grade=40, topic="x" * 500, context=["a"] * 10, missing_info=["a", "b", "c", "d"]
    )
    assert result.child_age is None and result.grade is None
    assert len(result.topic) <= analyze_node.MAX_TEXT
    assert len(result.context) == analyze_node.MAX_ITEMS
    assert len(result.missing_info) == 3


def test_age_groups() -> None:
    assert [age_group_for(a) for a in (0.5, 1, 3, 6, 12, None)] == [
        "baby", "toddler", "preschool", "school", "teen", None,
    ]  # fmt: skip


async def test_question_runs_analyze_before_retrieve() -> None:
    visited, final = await run_graph({"question": "Իմ 3 տարեկանը չի ուզում քնել", "language": "hy"})
    assert visited == ["guardrails", "route", "analyze", "retrieve", "rerank", "answer", "output_check"]
    assert final["analysis"]["child_age"] == 3.0
    assert final["analysis"]["age_group"] == "preschool"
    assert final["prompt_versions"]["analyze"] == "v2"


@pytest.mark.parametrize(
    ("question", "language"),
    [("Hello!", "en"), ("My child is not breathing", "en"), ("What's the capital of France?", "en")],
)
async def test_other_paths_skip_analyze(question: str, language: str) -> None:
    visited, final = await run_graph({"question": question, "language": language})
    assert "analyze" not in visited
    assert final.get("analysis") is None


async def test_analysis_error_continues_with_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*args):
        raise RuntimeError("model down")

    monkeypatch.setattr(analyze_node, "analyze_situation", broken)
    question = "Ինչպե՞ս օգնել երեխային քնել"
    visited, final = await run_graph({"question": question, "language": "hy"})
    assert final["status"] == "answered"
    assert "analysis_error" in final["review_flags"]
    assert final["analysis"]["search_query"] == question
    assert final["analysis"]["age_dependent"] is False
    assert visited[-2:] == ["answer", "output_check"]


async def test_llm_timeout_is_an_analysis_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.settings import get_settings

    async def slow(*args):
        await asyncio.sleep(10)

    monkeypatch.setattr(get_settings(), "router_provider", "llm")
    monkeypatch.setattr(analyze_node, "_llm_analyze", slow)
    monkeypatch.setattr(analyze_node, "ANALYZE_TIMEOUT_SECONDS", 0.01)
    # route uses the same setting: keep it on keywords so only the analysis is "slow"
    from app.chat.ai.nodes import route as route_node

    monkeypatch.setattr(route_node, "_llm_route", lambda q, h, lang: _fake_route_coro(route_node, q))
    _, final = await run_graph({"question": "Ինչպե՞ս օգնել երեխային քնել", "language": "hy"})
    assert "analysis_error" in final["review_flags"]
    assert final["status"] == "answered"


async def _fake_route_coro(route_node, question: str):
    return route_node._fake_route(question)


async def test_high_urgency_adds_specialist_referral(monkeypatch: pytest.MonkeyPatch) -> None:
    async def urgent(question, history, language):
        return SituationAnalysis(topic="school refusal", urgency="high", search_query=question)

    monkeypatch.setattr(analyze_node, "analyze_situation", urgent)
    _, final = await run_graph({"question": "Երեխաս ամիսներ է՝ դպրոց չի գնում", "language": "hy"})
    assert "high_urgency" in final["review_flags"]
    assert final["referral"] == {"kind": "family", "urgent": False}


def test_known_age_decides_the_age_group() -> None:
    # the model once returned "toddler" for a 3-year-old; code follows the age (3–6 = preschool)
    assert SituationAnalysis(child_age=3, age_group="toddler").age_group == "preschool"
    assert SituationAnalysis(age_group="teen").age_group == "teen"  # no age: the model's group stays
