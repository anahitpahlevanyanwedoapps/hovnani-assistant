from app.ai.state import ChatState


def output_check(state: ChatState) -> ChatState:
    """Check the answer before it reaches the user.

    TODO: no diagnosis or medication doses, sources present when passages were used, answer in the
    requested language; otherwise {"status": "refused"} with a safe fallback answer.
    """
    return {"status": "answered"}
