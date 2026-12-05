"""How well the sources support an answer. Computed in CODE from the graph result, never by the model.

    "high"   2+ cited passages and the best cited score >= RETRIEVE_MIN_SCORE + 0.2
    "medium" 1 cited passage, or only moderate scores
    "low"    weak scores (best < RETRIEVE_MIN_SCORE + 0.15), router low confidence, or passages were
             given but none was cited

When the reranker's scores were used (state["rerank"]["used"]), the cited passages' rerank_score is used
instead: "high" = 2+ cited and best >= RERANK_HIGH_SCORE, "low" = best < RERANK_MIN_SCORE + 0.15
(thresholds to tune with the evaluation).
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
RERANK_HIGH_SCORE = 0.5
RERANK_WEAK_MARGIN = 0.15  # same as nodes/rerank.WEAK_RERANK_MARGIN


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

    settings = get_settings()
    reranked = bool((state.get("rerank") or {}).get("used"))
    if reranked:
        scores = {p["id"]: p.get("rerank_score") or 0.0 for p in passages if p.get("id")}
        weak_below = settings.rerank_min_score + RERANK_WEAK_MARGIN
        high_from = RERANK_HIGH_SCORE
    else:
        scores = {p["id"]: p.get("score", 0.0) for p in passages if p.get("id")}
        weak_below = settings.retrieve_min_score + WEAK_MARGIN
        high_from = settings.retrieve_min_score + HIGH_MARGIN
    cited = [c for c in state.get("citations") or [] if c.get("id") in scores]
    flags = state.get("review_flags") or []
    if not cited or "router_low_confidence" in flags:
        return "low"
    best = max(scores[c["id"]] for c in cited)
    if best < round(weak_below, 6):
        return "low"
    if len(cited) >= 2 and best >= round(high_from, 6):
        return "high"
    return "medium"
