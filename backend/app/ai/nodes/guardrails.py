from app.ai.state import ChatState

MAX_QUESTION_CHARS = 2000


def guardrails(state: ChatState) -> ChatState:
    """Block input we must not process: an empty or too long question.

    TODO: prompt-injection detection and off-topic checks (e.g. a small classifier or LLM call)
    returning {"status": "blocked"}.
    """
    question = state.get("question", "").strip()
    if not question or len(question) > MAX_QUESTION_CHARS:
        return {"status": "blocked"}
    return {}
