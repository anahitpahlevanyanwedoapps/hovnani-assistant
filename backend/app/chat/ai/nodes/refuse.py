from app.chat.ai.prompt_files import load_prompt, prompt_version
from app.chat.ai.state import ChatState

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

# A "harmful" block may hide a cry for help, so that refusal always also points to emergency / crisis help.
HELP_INTRO = {
    "hy": "Եթե դուք կամ որևէ մեկը հիմա վտանգի մեջ է, խնդրում ենք դիմել օգնության՝",
    "en": "If you or someone else may be in danger right now, please get help:",
}


def refuse(state: ChatState) -> ChatState:
    """Polite refusal in the user's language, chosen by why the guardrails blocked the question.
    The "harmful" refusal adds the help lines from prompts/emergency_<language>.md."""
    reason = (state.get("guard") or {}).get("reason", "invalid_input")
    language = "en" if state.get("language") == "en" else "hy"
    if reason in REFUSALS and reason != "harmful":
        return {"answer": REFUSALS[reason][language], "status": "blocked"}
    return {
        "answer": f"{REFUSALS['harmful'][language]}\n\n{help_lines(language)}",
        "status": "blocked",
        "prompt_versions": {"refuse": prompt_version(f"emergency_{language}.md")},
    }


def help_lines(language: str) -> str:
    """HELP_INTRO + the bullet lines (who to call) of the reviewed emergency message."""
    bullets = [line.strip() for line in load_prompt(f"emergency_{language}.md").splitlines()]
    return "\n".join([HELP_INTRO[language], *(b for b in bullets if b.startswith("- "))])
