"""How well the sources support an answer. Computed in CODE from the graph result, never by the model.

    "high"   2+ cited passages and the best cited score >= RETRIEVE_MIN_SCORE + 0.2
    "medium" 1 cited passage, or only moderate scores
    "low"    weak scores (best < RETRIEVE_MIN_SCORE + 0.15), router low confidence, or passages were
             given but none was cited
    "none"   not covered / refused / blocked / off-topic / no sources
    None     no source answer was expected: converse (small talk, about), clarify, the age / grade
             question (clarify_fact), emergency

`output_check` stores it in the state for the paths it checks; the chat router, run.py and the eval call
compute_confidence on the final state, so every path (also not_covered, refuse, ...) gets its value.
"""

from typing import Literal

from app.core.settings import get_settings

Confidence = Literal["high", "medium", "low", "none"]
HIGH_MARGIN = 0.2
WEAK_MARGIN = 0.15  # same as retrieve.WEAK_SCORE_MARGIN ("retrieval_weak")


def compute_confidence(state: dict) -> Confidence | None:
    guard = (state.get("guard") or {}).get("decision")
    if guard == "emergency":
        return None
    if state.get("status") in ("refused", "blocked") or guard == "block":
        return "none"
    if state.get("asked_fact"):
        return None
    intent = (state.get("route") or {}).get("intent")
    if intent in ("small_talk", "about", "unclear"):
        return None
    passages = state.get("passages") or []
    if not passages:  # off-topic, not covered, search failed, general mode
        return "none"

    scores = {p["id"]: p.get("score", 0.0) for p in passages if p.get("id")}
    cited = [c for c in state.get("citations") or [] if c.get("id") in scores]
    flags = state.get("review_flags") or []
    if not cited or "router_low_confidence" in flags:
        return "low"
    min_score = get_settings().retrieve_min_score
    best = max(scores[c["id"]] for c in cited)
    if best < round(min_score + WEAK_MARGIN, 6):
        return "low"
    if len(cited) >= 2 and best >= round(min_score + HIGH_MARGIN, 6):
        return "high"
    return "medium"
