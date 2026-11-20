from app.ai.state import ChatState

# by guard["reason"]; anything not listed uses "harmful"
REFUSALS = {
    "invalid_input": {
        "hy": "Կներեք, այս հարցին չեմ կարող պատասխանել։ "
        "Խնդրում ենք ձևակերպել այլ կերպ (առավելագույնը 2000 նիշ)։",
        "en": "Sorry, I can't answer this question. Please rephrase it (2000 characters at most).",
    },
    "prompt_injection": {
        "hy": "Ես կարող եմ օգնել միայն երեխաների, ընտանիքի, դպրոցի և հավատքի մասին հարցերում։",
        "en": "I can only help with questions about children, family, school and faith.",
    },
    "harmful": {
        "hy": "Կներեք, այս հարցում չեմ կարող օգնել։",
        "en": "Sorry, I can't help with that request.",
    },
    # denied topics (dosing, diagnosis) are mainly checked on answers; the guardrail may also catch questions
    "denied_topic": {
        "hy": "Այս հարցին չեմ կարող մանրամասն պատասխանել։ Խնդրում ենք դիմել բժշկի կամ մասնագետի։",
        "en": "I can't answer this in detail. Please consult a doctor or specialist.",
    },
}


def refuse(state: ChatState) -> ChatState:
    """Polite refusal in the user's language, chosen by why the guardrails blocked the question."""
    reason = (state.get("guard") or {}).get("reason", "invalid_input")
    texts = REFUSALS.get(reason, REFUSALS["harmful"])
    language = "en" if state.get("language") == "en" else "hy"
    return {"answer": texts[language], "status": "blocked"}
