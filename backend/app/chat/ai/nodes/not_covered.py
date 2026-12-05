from app.chat.ai.state import ChatState
from app.knowledge.collections import get_collection

NOT_FOUND = {
    "hy": "Ցավոք, իմ աղբյուրներում այս հարցի պատասխանը չգտա։",
    "en": "Sorry, I couldn't find this in my sources.",
}
ASK_SPECIALIST = {
    "family": {
        "hy": "Կարող եք դիմել ընտանեկան մասնագետի կամ հոգեբանի։",
        "en": "You can ask a family specialist or a psychologist.",
    },
    "medical": {"hy": "Կարող եք դիմել բժշկի։", "en": "You can ask a doctor."},
    "priest": {"hy": "Կարող եք դիմել քահանայի։", "en": "You can ask a priest."},
}


def not_covered(state: ChatState) -> ChatState:
    """The sources don't cover the question (no fitting collection, or nothing found in it).

    Suggests the collection's specialist when it has one. An existing referral (e.g. medical, set by
    route) is kept.
    """
    language = "en" if state.get("language") == "en" else "hy"
    collection = get_collection(state.get("collection"))
    kind = collection.specialist_kind if collection else None

    text = NOT_FOUND[language]
    if kind:
        text += " " + ASK_SPECIALIST[kind][language]

    update: ChatState = {
        "answer": text,
        "status": "refused",
        "citations": [],
        "review_flags": ["not_covered"],
    }
    if kind and not state.get("referral"):
        update["referral"] = {"kind": kind, "urgent": False}
    return update
