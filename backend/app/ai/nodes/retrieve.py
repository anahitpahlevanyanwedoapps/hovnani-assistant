from app.ai.state import ChatState
from app.core.settings import get_settings
from app.knowledge.kb import search


async def retrieve(state: ChatState) -> ChatState:
    """Search the Knowledge Base, filtered by the chosen collection. Passages are numbered [1], [2]… in
    this order by the answer node. No collection -> no search."""
    collection = state.get("collection")
    if not collection:
        return {"passages": []}
    passages = await search(state["question"], collection, get_settings().retrieve_top_k)
    return {"passages": passages}
