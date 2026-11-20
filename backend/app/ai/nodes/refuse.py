from app.ai.state import ChatState

REFUSALS = {
    "hy": "Կներեք, այս հարցին չեմ կարող պատասխանել։ Խնդրում ենք ձևակերպել այլ կերպ (առավելագույնը 2000 նիշ)։",
    "en": "Sorry, I can't answer this question. Please rephrase it (2000 characters at most).",
}


def refuse(state: ChatState) -> ChatState:
    """Polite refusal in the user's language (used when guardrails blocked the question)."""
    return {"answer": REFUSALS.get(state.get("language", "hy"), REFUSALS["hy"]), "status": "blocked"}
