"""Step 3: the analysis is used for the Knowledge Base search and in the answer prompt (fake providers)."""

import pytest
from langchain_core.messages import AIMessage

from app.chat.ai.facts import QUESTIONS
from app.chat.ai.knowledge.kb import SearchResult
from app.chat.ai.nodes import analyze as analyze_node
from app.chat.ai.nodes import answer as answer_node
from app.chat.ai.nodes import retrieve as retrieve_node
from app.chat.ai.nodes.analyze import SituationAnalysis
from app.chat.ai.nodes.answer import _system_prompt, situation_block
from app.knowledge.collections import get_collection
from tests.conftest import run_graph


@pytest.fixture
def searched(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Records the query of every Knowledge Base search (the fake search result is kept)."""
    queries: list[str] = []
    real = retrieve_node.search_kb

    async def spy(query: str, collection: str, k: int) -> SearchResult:
        queries.append(query)
        return await real(query, collection, k)

    monkeypatch.setattr(retrieve_node, "search_kb", spy)
    return queries


@pytest.fixture
def system_prompts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Records the system prompt sent to the answer model."""
    seen: list[str] = []

    class SpyLLM:
        async def ainvoke(self, messages):
            seen.append(messages[0].content)
            return AIMessage(content="Պատասխան [1]։")

    monkeypatch.setattr(answer_node, "get_llm", lambda: SpyLLM())
    return seen


async def test_retrieve_uses_the_search_query(monkeypatch: pytest.MonkeyPatch, searched: list[str]) -> None:
    async def with_query(question, history, language):
        return SituationAnalysis(child_age=2, age_dependent=True, search_query="2 տարեկան երեխայի քնի ծես")

    monkeypatch.setattr(analyze_node, "analyze_situation", with_query)
    await run_graph({"question": "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել", "language": "hy"})
    assert searched == ["2 տարեկան երեխայի քնի ծես"]


async def test_retrieve_falls_back_to_the_question(
    monkeypatch: pytest.MonkeyPatch, searched: list[str]
) -> None:
    async def broken(*args):
        raise RuntimeError("down")

    monkeypatch.setattr(analyze_node, "analyze_situation", broken)
    question = "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"
    await run_graph({"question": question, "language": "hy"})
    assert searched == [question]


async def test_quick_reply_searches_for_the_original_question(searched: list[str]) -> None:
    history = [
        {"role": "user", "content": "Ինչպե՞ս օգնել երեխային քնել"},
        {"role": "assistant", "content": QUESTIONS["child_age"]["hy"], "asked_fact": "child_age"},
    ]
    await run_graph({"question": "1–3", "language": "hy", "history": history})
    assert searched == ["Ինչպե՞ս օգնել երեխային քնել"]  # fake analysis: search_query = the question


async def test_situation_reaches_the_answer_prompt(
    monkeypatch: pytest.MonkeyPatch, system_prompts: list[str]
) -> None:
    async def rich(question, history, language):
        return SituationAnalysis(
            child_age=2,
            topic="քուն",
            context=["արթնանում է գիշերը 3 անգամ"],
            already_tried=["լոգանք քնելուց առաջ"],
            goal="ամբողջ գիշեր քնել",
            age_dependent=True,
            search_query=question,
        )

    monkeypatch.setattr(analyze_node, "analyze_situation", rich)
    await run_graph({"question": "Իմ 2 տարեկանը գիշերը արթնանում է, չի ուզում քնել", "language": "hy"})
    prompt = system_prompts[0]
    assert "## Situation" in prompt
    assert "Child's age: 2 years" in prompt
    assert "toddler (1–3 years)" in prompt
    assert "Already tried: լոգանք քնելուց առաջ" in prompt
    assert "Goal: ամբողջ գիշեր քնել" in prompt
    assert "Not known" not in prompt


async def test_quick_reply_age_group_reaches_the_answer_prompt(system_prompts: list[str]) -> None:
    history = [
        {"role": "user", "content": "Ինչպե՞ս օգնել երեխային քնել"},
        {"role": "assistant", "content": QUESTIONS["child_age"]["hy"], "asked_fact": "child_age"},
    ]
    await run_graph({"question": "1–3", "language": "hy", "history": history})
    assert "Age group: toddler (1–3 years)" in system_prompts[0]
    assert "Context: 1–3 տարեկան" in system_prompts[0]


async def test_already_asked_and_still_unknown_is_marked(system_prompts: list[str]) -> None:
    history = [
        {"role": "user", "content": "Ինչպե՞ս օգնել երեխային քնել"},
        {"role": "assistant", "content": QUESTIONS["child_age"]["hy"], "asked_fact": "child_age"},
    ]
    await run_graph(
        {"question": "Իսկ եթե գիշերը արթնանում է ու չի ուզում քնել", "language": "hy", "history": history}
    )
    assert "Not known (do not ask for it): the child's age" in system_prompts[0]


def test_empty_fields_are_left_out() -> None:
    assert situation_block(None) == ""
    assert situation_block(SituationAnalysis(topic="x", search_query="x").model_dump()) == ""
    block = situation_block(SituationAnalysis(grade=5).model_dump(), ["grade"])
    assert block.splitlines()[1:] == ["- School grade: 5"]


def test_prompt_has_situation_rules_and_no_block_without_analysis() -> None:
    prompt = _system_prompt("hy", get_collection("parenting"), True)
    assert "Never ask for the child's age or grade" in prompt
    assert "## Situation (" not in prompt
