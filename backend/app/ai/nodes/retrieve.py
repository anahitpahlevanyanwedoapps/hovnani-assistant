from app.ai.state import ChatState
from app.core.settings import get_settings
from app.knowledge.kb import search_kb

# best kept passage scoring below RETRIEVE_MIN_SCORE + this -> review flag "retrieval_weak"
WEAK_SCORE_MARGIN = 0.15


async def retrieve(state: ChatState) -> ChatState:
    """Search the Knowledge Base, filtered by the chosen collection. Passages are numbered [1], [2]… in
    this order by the answer node. No collection -> no search.

    Review flags: "retrieval_error" (the search failed, so the user gets "not covered"), "retrieval_weak"
    (passages were found, but even the best one is only just above RETRIEVE_MIN_SCORE).
    """
    collection = state.get("collection")
    if not collection:
        return {"passages": []}
    settings = get_settings()
    result = await search_kb(state["question"], collection, settings.retrieve_top_k)
    update: ChatState = {"passages": result.passages}
    if result.failed:
        update["review_flags"] = ["retrieval_error"]
    elif result.passages:
        best = max(p["score"] for p in result.passages)
        if best < round(settings.retrieve_min_score + WEAK_SCORE_MARGIN, 6):
            update["review_flags"] = ["retrieval_weak"]
    return update
