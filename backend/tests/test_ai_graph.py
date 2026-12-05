import pytest
from langchain_core.messages import AIMessage

from app.ai.graph import build_graph, graph
from app.ai.nodes import answer as answer_node
from app.ai.nodes.refuse import REFUSALS


async def run_nodes(state: dict) -> tuple[list[str], dict]:
    """Run the graph once; return the visited node names (in order) and the final state."""
    visited: list[str] = []
    final: dict = {}
    async for mode, chunk in graph.astream(state, stream_mode=["updates", "values"]):
        if mode == "updates":
            visited.extend(chunk.keys())
        else:
            final = chunk
    return visited, final


async def test_normal_question_is_answered() -> None:
    visited, final = await run_nodes({"question": "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել", "language": "hy"})
    assert final["status"] == "answered"
    assert final["answer"].strip()
    assert final["collection"] == "parenting"  # fake router: "քնել" is a parenting keyword
    # fake KB passages [1] [2], cited by the fake LLM answer
    assert [c["id"] for c in final["citations"]] == ["fake-parenting-sleep-1", "fake-parenting-sleep-2"]
    assert visited == ["guardrails", "route", "analyze", "retrieve", "answer", "output_check"]


@pytest.mark.parametrize("question", ["", "   ", "ա" * 2001])
async def test_empty_or_too_long_question_is_blocked(question: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_llm():
        raise AssertionError("the answer node must not run for a blocked question")

    monkeypatch.setattr(answer_node, "get_llm", no_llm)
    visited, final = await run_nodes({"question": question, "language": "hy"})
    assert final["status"] == "blocked"
    assert "answer" not in visited
    assert visited == ["guardrails", "refuse"]
    assert final["answer"] == REFUSALS["invalid_input"]["hy"]


async def test_2000_chars_is_still_allowed() -> None:
    _, final = await run_nodes({"question": "ա" * 2000, "language": "hy"})
    assert (
        final["guard"]["decision"] == "allow"
    )  # passes the guardrails (the router then finds no collection)


async def test_refusal_follows_language() -> None:
    _, final = await run_nodes({"question": "", "language": "en"})
    assert final["answer"] == REFUSALS["invalid_input"]["en"]
    assert final["answer"].startswith("Sorry")


async def test_streams_tokens_from_answer_node() -> None:
    tokens: list[str] = []
    async for message, metadata in graph.astream(
        {"question": "How do I help my 2-year-old sleep?", "language": "en"}, stream_mode="messages"
    ):
        if metadata.get("langgraph_node") == "answer" and message.text:
            tokens.append(message.text)
    assert len(tokens) > 1  # really streamed, not one final blob
    assert "".join(tokens).strip()


async def test_history_and_passages_reach_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list = []

    class SpyLLM:
        async def ainvoke(self, messages):
            seen.extend(messages)
            return AIMessage(content="ok")

    monkeypatch.setattr(answer_node, "get_llm", lambda: SpyLLM())
    state = {
        "question": "Q?",
        "language": "en",
        "history": [{"role": "user", "content": "earlier"}, {"role": "assistant", "content": "reply"}],
        "passages": [{"text": "passage text", "source_title": "Book", "page": 3}],
    }
    await answer_node.answer(state)
    assert [m.type for m in seen] == ["system", "human", "ai", "human"]
    assert "English" in seen[0].text
    assert "passage text" in seen[-1].text and "Book" in seen[-1].text


def test_graph_has_expected_nodes() -> None:
    names = set(build_graph().get_graph().nodes) - {"__start__", "__end__"}
    assert names == {
        "guardrails",
        "route",
        "analyze",
        "clarify_fact",
        "retrieve",
        "answer",
        "output_check",
        "refuse",
        "emergency",
        "not_covered",
        "converse",
        "clarify",
        "off_topic",
    }
