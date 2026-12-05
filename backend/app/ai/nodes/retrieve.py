from app.ai.state import ChatState
from app.core.settings import get_settings
from app.knowledge.kb import search_kb

# best kept passage scoring below RETRIEVE_MIN_SCORE + this -> review flag "retrieval_weak"
WEAK_SCORE_MARGIN = 0.15


async def retrieve(state: ChatState) -> ChatState:
    """Search the Knowledge Base, filtered by the chosen collection. Passages are numbered [1], [2]… in
    this order by the answer node. No collection -> no search.

    Query: analysis.search_query from the `analyze` node (a short Armenian query built from the topic, age /
    grade and context), or the question when there is no analysis.

    Review flags: "retrieval_error" (the search failed, so the user gets "not covered"), "retrieval_weak"
    (passages were found, but even the best one is only just above RETRIEVE_MIN_SCORE),
    "retrieval_query_truncated" (a long question was searched with its end only; informational).
    With reranking on, `passages` are the unfiltered candidates and "retrieval_weak" is decided by the
    `rerank` node instead.
    """
    collection = state.get("collection")
    if not collection:
        return {"passages": []}
    settings = get_settings()
    query = (state.get("analysis") or {}).get("search_query") or state["question"]
    result = await search_kb(query, collection, settings.retrieve_top_k)
    update: ChatState = {"passages": result.passages}
    flags = ["retrieval_query_truncated"] if result.query_truncated else []
    if result.failed:
        flags.append("retrieval_error")
    elif result.passages and not result.candidates:
        best = max(p["score"] for p in result.passages)
        if best < round(settings.retrieve_min_score + WEAK_SCORE_MARGIN, 6):
            flags.append("retrieval_weak")
    if flags:
        update["review_flags"] = flags
    return update
