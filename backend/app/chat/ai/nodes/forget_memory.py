"""The `forget_memory` node: the user asked in the chat to forget the remembered child's age.

Fixed text in the user's language, no LLM. The graph never touches the database, so it only sets
`forget_memory`; the chat router then deletes the user's memory (app/memory/store.py), like the
"Forget child's age" item in the account menu.
"""

from app.chat.ai.state import ChatState

TEXTS = {
    "hy": (
        "Լավ, այլևս չեմ հիշում երեխայի տարիքը։ "
        "Եթե հետագայում այն կարևոր լինի պատասխանի համար, նորից կհարցնեմ։"
    ),
    "en": "Done, I no longer remember your child's age. If it matters for a later answer, I'll ask again.",
}


def forget_memory(state: ChatState) -> ChatState:
    language = "en" if state.get("language") == "en" else "hy"
    return {
        "answer": TEXTS[language],
        "status": "answered",
        "citations": [],
        "passages": [],
        "forget_memory": True,
    }
