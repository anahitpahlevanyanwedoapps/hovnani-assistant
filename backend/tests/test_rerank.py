"""Reranking (app/chat/ai/knowledge/rerank.py) and the KB candidates mode. No AWS: Rerank / Retrieve are
monkeypatched or replaced by a stub client."""

import time

import pytest

from app.chat.ai.knowledge import kb
from app.chat.ai.knowledge import rerank as rerank_mod
from app.chat.ai.knowledge.rerank import rerank, vector_fallback
from app.chat.ai.state import Passage
from app.core.settings import DEFAULT_RERANK_MODEL_ARN, Settings, get_settings


def passage(i: int, score: float, text: str = "", page: int | None = None) -> Passage:
    return Passage(
        id=f"chunk-{i}",
        text=text or f"text {i}",
        source_title=f"Book {i}",
        author=f"Author {i}",
        page=page if page is not None else i,
        collection="parenting",
        url=f"https://example.org/{i}",
        score=score,
    )


CANDIDATES = [passage(i, s) for i, s in enumerate([0.62, 0.55, 0.41, 0.33, 0.25, 0.12])]


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch):
    def use(name: str, **overrides: object) -> None:
        monkeypatch.setattr(get_settings(), "rerank_provider", name)
        for key, value in overrides.items():
            monkeypatch.setattr(get_settings(), key, value)

    return use


@pytest.fixture
def bedrock_returns(provider, monkeypatch: pytest.MonkeyPatch):
    """RERANK_PROVIDER=bedrock with _bedrock_rerank returning the given (index, score) pairs."""
    provider("bedrock")
    calls: list[tuple[str, list[str], int]] = []

    def set_results(results):
        def fake(query: str, texts: list[str], top_n: int):
            calls.append((query, texts, top_n))
            if isinstance(results, Exception):
                raise results
            return results

        monkeypatch.setattr(rerank_mod, "_bedrock_rerank", fake)
        return calls

    return set_results


# ---------- provider none ----------


async def test_none_returns_passages_unchanged(provider) -> None:
    provider("none")
    result = await rerank("query", CANDIDATES, 3)
    assert result.passages == CANDIDATES
    assert not result.used and result.error is None


# ---------- bedrock (mocked) ----------


async def test_bedrock_reorders_and_keeps_original_metadata(bedrock_returns) -> None:
    calls = bedrock_returns([(4, 0.91), (0, 0.70), (2, 0.35), (5, 0.20), (1, 0.15)])
    result = await rerank("how to sleep", CANDIDATES, 5)

    assert result.used and result.error is None
    assert [p["id"] for p in result.passages] == ["chunk-4", "chunk-0", "chunk-2", "chunk-5", "chunk-1"]
    first = result.passages[0]
    original = CANDIDATES[4]
    for key in ("id", "text", "source_title", "author", "page", "collection", "url"):
        assert first[key] == original[key]
    assert first["rerank_score"] == 0.91
    assert first["vector_score"] == first["score"] == 0.25  # vector score kept
    assert "rerank_score" not in CANDIDATES[4]  # originals are not modified
    assert calls[0][1] == [p["text"] for p in CANDIDATES] and calls[0][2] == 5


async def test_threshold_drops_weak_passages(bedrock_returns, provider) -> None:
    provider("bedrock", rerank_min_score=0.3)
    bedrock_returns([(3, 0.8), (1, 0.31), (0, 0.29), (2, 0.05), (4, 0.01)])
    result = await rerank("q", CANDIDATES, 5)
    assert [p["id"] for p in result.passages] == ["chunk-3", "chunk-1"]
    assert result.dropped_count == 3


async def test_all_dropped_gives_no_passages(bedrock_returns) -> None:
    bedrock_returns([(0, 0.05), (1, 0.01)])
    result = await rerank("q", CANDIDATES, 2)
    assert result.used and result.passages == [] and result.dropped_count == 2


@pytest.mark.parametrize(
    "results",
    [
        [(0, 0.9)],  # too few
        [(0, 0.9), (0, 0.8), (1, 0.7)],  # duplicate index
        [(0, 0.9), (1, 0.8), (99, 0.7)],  # index out of range
    ],
)
async def test_wrong_result_count_or_index_falls_back_to_vector_order(bedrock_returns, results) -> None:
    bedrock_returns(results)
    result = await rerank("q", CANDIDATES, 3)
    assert not result.used
    assert result.error and result.error.startswith("bad_response")
    assert [p["id"] for p in result.passages] == ["chunk-0", "chunk-1", "chunk-2"]
    assert all(p["rerank_score"] is None for p in result.passages)


class _ClientError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


@pytest.mark.parametrize("code", ["AccessDeniedException", "ThrottlingException", "ValidationException"])
async def test_aws_errors_fall_back_to_vector_order(
    bedrock_returns, provider, code: str, caplog: pytest.LogCaptureFixture
) -> None:
    provider("bedrock", rerank_top_n=5, retrieve_min_score=0.3)
    bedrock_returns(_ClientError(code))
    result = await rerank("q", CANDIDATES)
    assert result.error == code and not result.used
    # the old behavior: vector order, only passages >= RETRIEVE_MIN_SCORE, at most RERANK_TOP_N
    assert [p["id"] for p in result.passages] == ["chunk-0", "chunk-1", "chunk-2", "chunk-3"]
    if code == "AccessDeniedException":
        assert "bedrock:Rerank" in caplog.text


async def test_timeout_falls_back_to_vector_order(provider, monkeypatch: pytest.MonkeyPatch) -> None:
    provider("bedrock", rerank_timeout_seconds=0.05)

    def slow(query: str, texts: list[str], top_n: int):
        time.sleep(0.3)
        return [(0, 0.9)]

    monkeypatch.setattr(rerank_mod, "_bedrock_rerank", slow)
    result = await rerank("q", CANDIDATES, 2)
    assert result.error == "timeout" and not result.used
    assert [p["id"] for p in result.passages] == ["chunk-0", "chunk-1"]


async def test_no_candidates_makes_no_call(bedrock_returns) -> None:
    calls = bedrock_returns(AssertionError("must not be called"))
    result = await rerank("q", [], 5)
    assert result.passages == [] and calls == []


def test_bedrock_request_shape(provider, monkeypatch: pytest.MonkeyPatch) -> None:
    provider("bedrock", rerank_model_arn="arn:aws:bedrock:us-east-1::foundation-model/cohere.rerank-v3-5:0")
    sent: dict = {}

    class StubClient:
        def rerank(self, **kwargs):
            sent.update(kwargs)
            return {"results": [{"index": 1, "relevanceScore": 0.4}, {"index": 0, "relevanceScore": 0.8}]}

    monkeypatch.setattr(rerank_mod, "_client", lambda: StubClient())
    assert rerank_mod._bedrock_rerank("question", ["a", "b"], 2) == [(0, 0.8), (1, 0.4)]
    assert sent["queries"] == [{"type": "TEXT", "textQuery": {"text": "question"}}]
    assert sent["sources"][1] == {
        "type": "INLINE",
        "inlineDocumentSource": {"type": "TEXT", "textDocument": {"text": "b"}},
    }
    config = sent["rerankingConfiguration"]
    assert config["type"] == "BEDROCK_RERANKING_MODEL"
    assert config["bedrockRerankingConfiguration"] == {
        "numberOfResults": 2,
        "modelConfiguration": {
            "modelArn": "arn:aws:bedrock:us-east-1::foundation-model/cohere.rerank-v3-5:0"
        },
    }


# ---------- fake ----------


async def test_fake_scores_by_word_overlap(provider) -> None:
    provider("fake", rerank_min_score=0.1)
    candidates = [
        passage(0, 0.9, "weather report for tomorrow"),
        passage(1, 0.5, "bedtime routine helps a toddler sleep"),
        passage(2, 0.4, "toddler sleep"),
    ]
    result = await rerank("toddler bedtime sleep", candidates, 3)
    assert result.used
    assert [p["id"] for p in result.passages] == ["chunk-1", "chunk-2"]  # chunk-0 shares no words: dropped
    assert result.passages[0]["rerank_score"] == 1.0
    assert result.dropped_count == 1


# ---------- fallback helper ----------


def test_vector_fallback_sorts_filters_and_cuts(provider) -> None:
    provider("bedrock", retrieve_min_score=0.3)
    shuffled = [CANDIDATES[3], CANDIDATES[0], CANDIDATES[5], CANDIDATES[1]]
    assert [p["id"] for p in vector_fallback(shuffled, 2)] == ["chunk-0", "chunk-1"]


# ---------- settings ----------


def test_model_arn_defaults_to_the_region() -> None:
    s = Settings(_env_file=None, secret_key="x" * 32, aws_region="eu-central-1")  # type: ignore[call-arg]
    assert s.rerank_model_arn == DEFAULT_RERANK_MODEL_ARN.format(region="eu-central-1")
    custom = Settings(
        _env_file=None, secret_key="x" * 32, aws_region="eu-central-1", rerank_model_arn="arn:x"
    )  # type: ignore[call-arg]
    assert custom.rerank_model_arn == "arn:x"


def test_bedrock_rerank_needs_a_region() -> None:
    with pytest.raises(ValueError, match="RERANK_PROVIDER=bedrock needs AWS_REGION"):
        Settings(_env_file=None, secret_key="x" * 32, aws_region="", rerank_provider="bedrock")  # type: ignore[call-arg]


# ---------- kb candidates mode ----------


@pytest.fixture
def bedrock_kb(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    monkeypatch.setattr(get_settings(), "knowledge_provider", "bedrock")
    asked: list[int] = []

    def fake_retrieve(query: str, collection: str, k: int):
        asked.append(k)
        return [dict(p) for p in CANDIDATES]

    monkeypatch.setattr(kb, "_bedrock_search", fake_retrieve)
    return asked


async def test_kb_without_rerank_is_unchanged(bedrock_kb: list[int], provider) -> None:
    provider("none", retrieve_min_score=0.3, retrieve_candidates=20)
    result = await kb.search_kb("q", "parenting", 5)
    assert bedrock_kb == [5]
    assert [p["id"] for p in result.passages] == ["chunk-0", "chunk-1", "chunk-2", "chunk-3"]
    assert not result.candidates


async def test_kb_with_rerank_asks_for_unfiltered_candidates(bedrock_kb: list[int], provider) -> None:
    provider("fake", retrieve_min_score=0.3, retrieve_candidates=20)
    result = await kb.search_kb("q", "parenting", 5)
    assert bedrock_kb == [20]
    assert len(result.passages) == len(CANDIDATES)  # no RETRIEVE_MIN_SCORE filter
    assert result.candidates


async def test_marketplace_model_access_denied_is_named(
    bedrock_returns, caplog: pytest.LogCaptureFixture
) -> None:
    exc = _ClientError("ValidationException")
    exc.response["Error"]["Message"] = (
        "Model access is denied due to INVALID_PAYMENT_INSTRUMENT: a valid payment instrument is needed"
    )
    bedrock_returns(exc)
    result = await rerank("q", CANDIDATES, 2)
    assert result.error == "model_access_denied" and not result.used
    assert [p["id"] for p in result.passages] == ["chunk-0", "chunk-1"]
    assert "payment method" in caplog.text and "INVALID_PAYMENT_INSTRUMENT" in caplog.text


# ---------- llm provider (model replaced) ----------


@pytest.fixture
def llm_scores(provider, monkeypatch: pytest.MonkeyPatch):
    """RERANK_PROVIDER=llm with _llm_scores returning {index: score} (or raising)."""
    provider("llm")
    seen: list[tuple[str, list[str]]] = []

    def set_scores(scores):
        async def fake(query: str, texts: list[str]):
            seen.append((query, texts))
            if isinstance(scores, Exception):
                raise scores
            return [rerank_mod.ChunkScore(index=i, score=s) for i, s in scores.items()]

        monkeypatch.setattr(rerank_mod, "_llm_scores", fake)
        return seen

    return set_scores


async def test_llm_reorders_by_score_and_keeps_metadata(llm_scores) -> None:
    seen = llm_scores({0: 0.2, 1: 0.05, 2: 0.95, 3: 0.6, 4: 0.6, 5: 0.0})
    result = await rerank("how to sleep", CANDIDATES, 3)
    assert result.used and result.error is None
    assert [p["id"] for p in result.passages] == ["chunk-2", "chunk-3", "chunk-4"]  # tie keeps vector order
    assert result.passages[0]["source_title"] == "Book 2" and result.passages[0]["page"] == 2
    assert result.passages[0]["rerank_score"] == 0.95 and result.passages[0]["vector_score"] == 0.41
    assert result.prompt_version == "v1"
    assert seen[0][1] == [p["text"] for p in CANDIDATES]  # every candidate is scored


@pytest.mark.parametrize(
    "scores",
    [
        {0: 0.9, 1: 0.8},  # missing indexes
        {i: 0.5 for i in range(7)},  # an index that doesn't exist
    ],
)
async def test_llm_incomplete_scores_fall_back(llm_scores, scores) -> None:
    llm_scores(scores)
    result = await rerank("q", CANDIDATES, 3)
    assert not result.used and result.error.startswith("bad_response")
    assert [p["id"] for p in result.passages] == ["chunk-0", "chunk-1", "chunk-2"]


async def test_llm_duplicate_index_falls_back(provider, monkeypatch: pytest.MonkeyPatch) -> None:
    provider("llm")

    async def dup(query: str, texts: list[str]):
        return [rerank_mod.ChunkScore(index=0, score=0.9)] * len(texts)

    monkeypatch.setattr(rerank_mod, "_llm_scores", dup)
    result = await rerank("q", CANDIDATES, 3)
    assert result.error.startswith("bad_response")


async def test_llm_error_and_timeout_fall_back(llm_scores, provider, monkeypatch: pytest.MonkeyPatch) -> None:
    llm_scores(_ClientError("ThrottlingException"))
    result = await rerank("q", CANDIDATES, 2)
    assert result.error == "ThrottlingException" and [p["id"] for p in result.passages] == [
        "chunk-0",
        "chunk-1",
    ]

    provider("llm", rerank_timeout_seconds=0.05)

    async def slow(query: str, texts: list[str]):
        import asyncio

        await asyncio.sleep(1)
        return []

    monkeypatch.setattr(rerank_mod, "_llm_scores", slow)
    result = await rerank("q", CANDIDATES, 2)
    assert result.error == "timeout" and not result.used


def test_llm_scores_reject_out_of_range_values() -> None:
    with pytest.raises(ValueError):
        rerank_mod.ChunkScore(index=0, score=1.5)
    with pytest.raises(ValueError):
        rerank_mod.ChunkScore(index=-1, score=0.5)


def test_llm_rerank_needs_a_model() -> None:
    with pytest.raises(ValueError, match="RERANK_PROVIDER=llm needs"):
        Settings(  # type: ignore[call-arg]
            _env_file=None,
            secret_key="x" * 32,
            aws_region="us-east-1",
            rerank_provider="llm",
            bedrock_model_id="",
        )
