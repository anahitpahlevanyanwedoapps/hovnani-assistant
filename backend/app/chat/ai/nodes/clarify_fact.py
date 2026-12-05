"""The `clarify_fact` node: ask for ONE missing key fact (the child's age or grade) before answering.

Reached only from `analyze` when a required fact of the collection is missing, the answer depends on it
(analysis.age_dependent) and it was not asked earlier in this conversation (rules in app/chat/ai/graph.py and
app/chat/ai/facts.py). Fixed text in the user's language plus quick replies; no Knowledge Base search, no LLM.
"""

from app.chat.ai.facts import QUESTIONS, QUICK_REPLIES, asked_facts, missing_fact
from app.chat.ai.state import ChatState
from app.knowledge.collections import get_collection


def fact_to_ask(state: ChatState) -> str | None:
    """The fact to ask for now, or None (then the graph answers)."""
    analysis = state.get("analysis") or {}
    collection = get_collection(state.get("collection"))
    if not collection or not collection.required_facts or not analysis.get("age_dependent"):
        return None
    answered = (state.get("fact_reply") or {}).get("fact")
    fact = missing_fact(collection.required_facts, analysis, answered)
    if fact is None or fact in asked_facts(state.get("history", [])):
        return None
    return fact


def clarify_fact(state: ChatState) -> ChatState:
    language = "en" if state.get("language") == "en" else "hy"
    fact = fact_to_ask(state) or "child_age"  # the graph only comes here when there is one
    return {
        "answer": QUESTIONS[fact][language],
        "status": "answered",
        "citations": [],
        "passages": [],
        "asked_fact": fact,
        "quick_replies": list(QUICK_REPLIES[fact]),
        "review_flags": ["asked_for_info"],
    }
