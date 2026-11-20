from app.ai.state import ChatState


def retrieve(state: ChatState) -> ChatState:
    """Find source passages for the question.

    TODO: vector search in state["collection"] (top-k chunks with source title, author, page, url).
    """
    return {"passages": []}
