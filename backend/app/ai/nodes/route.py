from app.ai.state import ChatState


def route(state: ChatState) -> ChatState:
    """Pick the knowledge collection to search.

    TODO: classify the question (parenting / school / faith / ...) and set "collection";
    also set "referral" when the topic clearly needs a doctor, priest or family specialist.
    """
    return {"collection": "general"}
