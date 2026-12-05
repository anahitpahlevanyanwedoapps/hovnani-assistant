"""The `rerank` node in the graph (retrieve -> rerank -> answer). No AWS: Retrieve and Rerank are
monkeypatched, the answer model is FakeLLM."""

import time

import pytest

from app.chat.ai.confidence import compute_confidence
from app.chat.ai.knowledge import kb
from app.chat.ai.knowledge import rerank as rerank_mod
from app.chat.ai.nodes import answer as answer_node
from app.chat.ai.nodes.rerank import MAX_QUERY_CHARS, SEARCH_QUERY_CHARS, rerank_query
from app.chat.ai.state import Passage
from app.core.settings import get_settings
from tests.conftest import FakeLLM, forbid_answer_model, run_graph

QUESTION = "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"  # fake router: parenting; fake analysis: age 2
PATH = ["guardrails", "route", "analyze", "retrieve", "rerank"]


def passage(i: int, score: float) -> Passage:
    return Passage(
        id=f"chunk-{i}",
        text=f"passage text {i}",
        source_title=f"Book {i}",
        author=f"Author {i}",
        page=10 + i,
        collection="parenting",
        url=f"https://example.org/{i}",
        score=score,
    )


# vector order: chunk-0 best ... chunk-5 worst (below RETRIEVE_MIN_SCORE=0.3)
CANDIDATES = [passage(i, s) for i, s in enumerate([0.62, 0.55, 0.41, 0.33, 0.31, 0.12])]


class _ClientError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


@pytest.fixture
def setup(monkeypatch: pytest.MonkeyPatch):
    """Bedrock KB + Bedrock rerank, both replaced. Returns a configure(results, provider=..., **settings)
    function; `results` is what Rerank returns (list of (index, score)) or an exception to raise."""
    settings = get_settings()
    monkeypatch.setattr(settings, "knowledge_provider", "bedrock")
    monkeypatch.setattr(settings, "retrieve_min_score", 0.3)
    monkeypatch.setattr(settings, "retrieve_top_k", 5)
    monkeypatch.setattr(settings, "retrieve_candidates", 20)
    monkeypatch.setattr(settings, "rerank_top_n", 5)
    monkeypatch.setattr(settings, "rerank_min_score", 0.1)
    calls: dict[str, list] = {"retrieve_k": [], "rerank": []}

    def fake_retrieve(query: str, collection: str, k: int):
        calls["retrieve_k"].append(k)
        return [dict(p) for p in CANDIDATES]

    monkeypatch.setattr(kb, "_bedrock_search", fake_retrieve)
    monkeypatch.setattr(answer_node, "get_llm", lambda: FakeLLM("Ծես պահեք [1]։ Պառկեցրեք քնկոտ [2]։"))

    def configure(results=None, provider: str = "bedrock", **overrides: object):
        monkeypatch.setattr(settings, "rerank_provider", provider)
        for key, value in overrides.items():
            monkeypatch.setattr(settings, key, value)

        def fake_rerank(query: str, texts: list[str], top_n: int):
            calls["rerank"].append((query, texts, top_n))
            if isinstance(results, Exception):
                raise results
            if callable(results):
                return results()
            return results

        monkeypatch.setattr(rerank_mod, "_bedrock_rerank", fake_rerank)
        return calls

    return configure


def ids(items: list[dict]) -> list[str]:
    return [p["id"] for p in items]


# ---------- reranked order, numbering and citations ----------


async def test_citations_follow_the_reranked_numbering(setup) -> None:
    calls = setup([(4, 0.92), (2, 0.71), (0, 0.6), (1, 0.4), (3, 0.3)])
    visited, final = await run_graph({"question": QUESTION, "language": "hy"})

    assert visited == [*PATH, "answer", "output_check"]
    assert calls["retrieve_k"] == [20]  # RETRIEVE_CANDIDATES
    assert len(calls["rerank"][0][1]) == len(CANDIDATES)  # all candidates, also the one below 0.3
    # [1] = chunk-4 and [2] = chunk-2 after reranking (they were 5th and 3rd in vector order)
    assert ids(final["passages"]) == ["chunk-4", "chunk-2", "chunk-0", "chunk-1", "chunk-3"]
    assert final["citations"] == [
        {
            "id": "chunk-4",
            "sourceTitle": "Book 4",
            "author": "Author 4",
            "page": 14,
            "collection": "parenting",
            "url": "https://example.org/4",
        },
        {
            "id": "chunk-2",
            "sourceTitle": "Book 2",
            "author": "Author 2",
            "page": 12,
            "collection": "parenting",
            "url": "https://example.org/2",
        },
    ]  # frontend Citation shape: no vector / rerank scores
    first = final["passages"][0]
    assert first["rerank_score"] == 0.92 and first["vector_score"] == first["score"] == 0.31
    assert final["status"] == "answered"
    assert final["review_flags"] == []


async def test_rerank_info_in_state(setup) -> None:
    setup([(4, 0.92), (2, 0.71), (0, 0.6), (1, 0.4), (3, 0.3)])
    _, final = await run_graph({"question": QUESTION, "language": "hy"})
    info = final["rerank"]
    assert {k: info[k] for k in ("used", "provider", "candidates", "kept", "dropped", "error")} == {
        "used": True,
        "provider": "bedrock",
        "candidates": 6,
        "kept": 5,
        "dropped": 0,
        "error": None,
    }
    assert isinstance(info["latency_ms"], int)
    assert ids(info["before"]) == ids(CANDIDATES)
    assert ids(info["after"]) == ids(final["passages"])
    assert info["before"][0] == {
        "id": "chunk-0",
        "title": "Book 0",
        "page": 10,
        "vector_score": 0.62,
        "rerank_score": None,
    }


async def test_threshold_drops_weak_chunks(setup) -> None:
    setup([(1, 0.8), (0, 0.6), (2, 0.3), (3, 0.2), (4, 0.1)], rerank_min_score=0.5)
    _, final = await run_graph({"question": QUESTION, "language": "hy"})
    assert ids(final["passages"]) == ["chunk-1", "chunk-0"]
    assert final["rerank"]["dropped"] == 3
    assert [c["id"] for c in final["citations"]] == ["chunk-1", "chunk-0"]


async def test_all_dropped_is_not_covered(setup, monkeypatch: pytest.MonkeyPatch) -> None:
    setup([(0, 0.09), (1, 0.05), (2, 0.03), (3, 0.02), (4, 0.01)])
    forbid_answer_model(monkeypatch)
    visited, final = await run_graph({"question": QUESTION, "language": "hy"})
    assert visited == [*PATH, "not_covered"]
    assert final["status"] == "refused"
    assert final["passages"] == []
    assert final["review_flags"] == ["rerank_dropped_all", "not_covered"]
    assert compute_confidence(final) == "none"


# ---------- failures -> vector-order fallback ----------


@pytest.mark.parametrize("code", ["ThrottlingException", "AccessDeniedException", "ValidationException"])
async def test_rerank_error_falls_back_to_vector_order(setup, code: str) -> None:
    setup(_ClientError(code))
    _, final = await run_graph({"question": QUESTION, "language": "hy"})
    # the old behavior: vector order, >= RETRIEVE_MIN_SCORE (chunk-5 dropped), at most RERANK_TOP_N
    assert ids(final["passages"]) == ["chunk-0", "chunk-1", "chunk-2", "chunk-3", "chunk-4"]
    assert [c["id"] for c in final["citations"]] == ["chunk-0", "chunk-1"]
    assert final["status"] == "answered"
    assert final["review_flags"] == ["rerank_error"]
    assert final["rerank"]["used"] is False and final["rerank"]["error"] == code


async def test_rerank_timeout_falls_back_to_vector_order(setup) -> None:
    def slow():
        time.sleep(0.3)
        return [(4, 0.9)]

    setup(slow, rerank_timeout_seconds=0.05)
    _, final = await run_graph({"question": QUESTION, "language": "hy"})
    assert ids(final["passages"])[:2] == ["chunk-0", "chunk-1"]
    assert final["rerank"]["error"] == "timeout"
    assert final["review_flags"] == ["rerank_error"]


async def test_wrong_result_count_falls_back(setup) -> None:
    setup([(4, 0.9), (2, 0.7)])  # asked for 5
    _, final = await run_graph({"question": QUESTION, "language": "hy"})
    assert ids(final["passages"]) == ["chunk-0", "chunk-1", "chunk-2", "chunk-3", "chunk-4"]
    assert final["rerank"]["error"].startswith("bad_response")
    assert final["review_flags"] == ["rerank_error"]


async def test_fallback_uses_vector_confidence(setup) -> None:
    setup(_ClientError("ThrottlingException"))
    _, final = await run_graph({"question": QUESTION, "language": "hy"})
    # vector rules: 2 cited, best 0.62 >= 0.3 + 0.2
    assert compute_confidence(final) == "high"


async def test_search_failure_skips_rerank(setup, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = setup([(0, 0.9)])

    def broken(query: str, collection: str, k: int):
        raise _ClientError("InternalServerException")

    monkeypatch.setattr(kb, "_bedrock_search", broken)
    visited, final = await run_graph({"question": QUESTION, "language": "hy"})
    assert visited == [*PATH, "not_covered"]
    assert calls["rerank"] == []
    assert "rerank" not in final
    assert final["review_flags"] == ["retrieval_error", "not_covered"]


# ---------- provider none = the old behavior ----------


async def test_provider_none_behaves_exactly_as_before(setup) -> None:
    calls = setup(AssertionError("Rerank must not be called"), provider="none")
    visited, final = await run_graph({"question": QUESTION, "language": "hy"})
    assert visited == [*PATH, "answer", "output_check"]  # rerank is a pass-through
    assert calls["retrieve_k"] == [5]  # RETRIEVE_TOP_K, not RETRIEVE_CANDIDATES
    assert calls["rerank"] == []
    # vector order with the RETRIEVE_MIN_SCORE filter, passages exactly as the KB returned them
    assert final["passages"] == [p for p in CANDIDATES if p["score"] >= 0.3]
    assert "rerank" not in final
    assert [c["id"] for c in final["citations"]] == ["chunk-0", "chunk-1"]
    assert final["review_flags"] == []
    assert compute_confidence(final) == "high"


async def test_fake_provider_runs_without_aws(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "rerank_provider", "fake")
    monkeypatch.setattr(get_settings(), "rerank_min_score", 0.0)

    def no_aws():
        raise AssertionError("no AWS client in the fake provider")

    monkeypatch.setattr(rerank_mod, "_client", no_aws)
    _, final = await run_graph({"question": QUESTION, "language": "hy"})  # fake KB: 2 canned passages
    assert final["status"] == "answered"
    assert final["rerank"]["used"] is True and final["rerank"]["provider"] == "fake"
    assert {p["id"] for p in final["passages"]} == {"fake-parenting-sleep-1", "fake-parenting-sleep-2"}


# ---------- confidence and weak flag with rerank scores ----------


async def test_rerank_confidence_high(setup) -> None:
    setup([(4, 0.55), (2, 0.5), (0, 0.4), (1, 0.3), (3, 0.2)])
    _, final = await run_graph({"question": QUESTION, "language": "hy"})
    assert compute_confidence(final) == "high"  # 2 cited, best rerank 0.55 >= 0.5 (vector best was 0.41)


async def test_rerank_confidence_medium_below_high_score(setup) -> None:
    setup([(0, 0.45), (1, 0.4), (2, 0.3), (3, 0.2), (4, 0.15)])
    _, final = await run_graph({"question": QUESTION, "language": "hy"})
    # by vector score this would be "high" (0.62); the reranker is less sure
    assert compute_confidence(final) == "medium"


async def test_weak_rerank_scores_flag_retrieval_weak_and_low_confidence(setup) -> None:
    setup([(0, 0.2), (1, 0.15), (2, 0.12), (3, 0.11), (4, 0.1)])
    _, final = await run_graph({"question": QUESTION, "language": "hy"})
    assert final["review_flags"] == ["retrieval_weak"]  # best 0.2 < RERANK_MIN_SCORE 0.1 + 0.15
    assert compute_confidence(final) == "low"


# ---------- reranker query ----------


def test_query_is_analysis_query_plus_question() -> None:
    assert rerank_query("Ինչպե՞ս քնեցնել", "քուն 2 տարեկան") == "քուն 2 տարեկան\nԻնչպե՞ս քնեցնել"


def test_query_without_analysis_or_same_text_is_the_question() -> None:
    assert rerank_query(" հարց ", None) == "հարց"
    assert rerank_query("հարց", "հարց") == "հարց"


def test_long_query_is_capped_and_keeps_the_question_end() -> None:
    question = ("երկար պատմություն " * 200) + "ինչպե՞ս քնեցնել"
    query = rerank_query(question, "ա" * 500)
    assert len(query) <= MAX_QUERY_CHARS
    assert query.startswith("ա" * SEARCH_QUERY_CHARS + "\n")
    assert query.endswith("ինչպե՞ս քնեցնել")


async def test_node_sends_the_combined_query(setup) -> None:
    calls = setup([(0, 0.9), (1, 0.8), (2, 0.7), (3, 0.6), (4, 0.5)])
    await run_graph({"question": QUESTION, "language": "hy"})
    # the fake analysis uses the question as its search query, so it isn't repeated
    assert calls["rerank"][0][0] == QUESTION


async def test_llm_provider_in_graph_records_prompt_version(setup, monkeypatch: pytest.MonkeyPatch) -> None:
    setup(provider="llm")

    async def scores(query: str, texts: list[str]):
        return [
            rerank_mod.ChunkScore(index=i, score=[0.1, 0.2, 0.3, 0.4, 0.9, 0.0][i]) for i in range(len(texts))
        ]

    monkeypatch.setattr(rerank_mod, "_llm_scores", scores)
    _, final = await run_graph({"question": QUESTION, "language": "hy"})
    assert ids(final["passages"]) == ["chunk-4", "chunk-3", "chunk-2", "chunk-1", "chunk-0"]
    assert final["rerank"]["provider"] == "llm" and final["rerank"]["used"]
    assert final["prompt_versions"]["rerank"] == "v1"
    assert final["citations"][0]["id"] == "chunk-4"
