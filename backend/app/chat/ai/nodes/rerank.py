"""The `rerank` node: reorders the Knowledge Base candidates between retrieve and answer.

Skipped (no state change) when RERANK_PROVIDER=none, or when there are no passages (no collection, search
failed, nothing found). Otherwise `passages` is replaced by the reranked ones, so the answer node numbers
them [1..n] in the NEW order and citations map to the right source_title / page.

Query for the reranker: analysis.search_query (short, built by `analyze`) + the original question (it carries
the user's intent), at most MAX_QUERY_CHARS (the question is cut to its end at a word boundary).

Review flags: "rerank_error" (reranking failed, the vector order was used), "rerank_dropped_all" (candidates
existed but none passed RERANK_MIN_SCORE: the user gets "not covered"), "retrieval_weak" (best rerank score
< RERANK_MIN_SCORE + WEAK_RERANK_MARGIN; with the fallback the vector rule from the retrieve node).
"""

from app.chat.ai.knowledge.kb import search_query
from app.chat.ai.knowledge.rerank import rerank as rerank_passages
from app.chat.ai.nodes.retrieve import WEAK_SCORE_MARGIN
from app.chat.ai.state import ChatState, Passage
from app.core.settings import get_settings

MAX_QUERY_CHARS = 1000
SEARCH_QUERY_CHARS = 300  # the analysis query is short; never let it crowd out the question
WEAK_RERANK_MARGIN = 0.15  # tune later with the evaluation


def rerank_query(question: str, analysis_query: str | None) -> str:
    """analysis.search_query + the question, at most MAX_QUERY_CHARS (the question keeps its end)."""
    question = question.strip()
    prefix = (analysis_query or "").strip()[:SEARCH_QUERY_CHARS]
    if not prefix or prefix == question:
        return search_query(question, MAX_QUERY_CHARS)
    return f"{prefix}\n{search_query(question, MAX_QUERY_CHARS - len(prefix) - 1)}"


def _brief(passages: list[Passage]) -> list[dict]:
    return [
        {
            "id": p["id"],
            "title": p["source_title"],
            "page": p.get("page"),
            "vector_score": round(p.get("vector_score", p["score"]), 4),
            "rerank_score": None if p.get("rerank_score") is None else round(p["rerank_score"], 4),  # type: ignore[arg-type]
        }
        for p in passages
    ]


async def rerank(state: ChatState) -> ChatState:
    settings = get_settings()
    candidates: list[Passage] = state.get("passages") or []  # type: ignore[assignment]
    if settings.rerank_provider == "none" or not candidates:
        return {}

    query = rerank_query(state["question"], (state.get("analysis") or {}).get("search_query"))
    result = await rerank_passages(query, candidates, settings.rerank_top_n)

    info = {
        "used": result.used,
        "provider": settings.rerank_provider,
        "candidates": len(candidates),
        "kept": len(result.passages),
        "dropped": result.dropped_count,
        "error": result.error,
        "latency_ms": result.latency_ms,
        "before": _brief(candidates),  # for run.py / the eval: the vector order
        "after": _brief(result.passages),
    }
    flags: list[str] = []
    if result.error:
        flags.append("rerank_error")
    if result.used and not result.passages:
        flags.append("rerank_dropped_all")
    if result.passages:
        if result.used:
            best = max(p.get("rerank_score") or 0.0 for p in result.passages)
            weak = best < round(settings.rerank_min_score + WEAK_RERANK_MARGIN, 6)
        else:
            best = max(p["score"] for p in result.passages)
            weak = best < round(settings.retrieve_min_score + WEAK_SCORE_MARGIN, 6)
        if weak:
            flags.append("retrieval_weak")

    update: ChatState = {"passages": result.passages, "rerank": info}
    if result.prompt_version:
        update["prompt_versions"] = {"rerank": result.prompt_version}
    if flags:
        update["review_flags"] = flags
    return update
