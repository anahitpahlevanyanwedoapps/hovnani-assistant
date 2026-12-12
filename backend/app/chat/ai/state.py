import operator
from typing import Annotated, Literal, NotRequired, TypedDict


def _merge(old: dict | None, new: dict | None) -> dict:
    """Reducer for dict keys: later nodes add entries."""
    return {**(old or {}), **(new or {})}


Language = Literal["hy", "en"]
Status = Literal["answered", "refused", "blocked"]


class ChatState(TypedDict, total=False):
    """Everything the graph knows about one question. Nodes return only the keys they change."""

    question: str
    # earlier turns, oldest first: [{"role": "user" | "assistant", "content": "..."}]; an assistant turn
    # that asked for a fact also has "asked_fact": "child_age" | "grade" (see app/chat/ai/facts.py)
    history: list[dict]
    # what happened before `history`: a short running summary of the conversation's older messages
    # (app/chat/ai/summary.py), None for short conversations. Context only, never a source.
    summary: str | None
    language: Language
    # the child's age remembered from earlier conversations (app/memory, loaded by the chat router):
    # {"child_age": 5.2} or {"age_group": "preschool", "age_range": "3–6"}; None = nothing remembered.
    # Used by `analyze` only when this conversation gives no age (see facts.apply_saved_facts).
    saved_facts: dict | None
    # set by `forget_memory`: the user asked to forget the remembered child's age; the chat router clears it
    forget_memory: bool | None
    # set by `route`: {"intent", "collection", "confidence", "topic", "medical"} (see RouteInfo)
    route: dict | None
    # knowledge collection picked by `route` (a slug from collections.yaml), None = no fitting collection
    collection: str | None
    # set by `analyze` for questions: SituationAnalysis.model_dump() (app/chat/ai/nodes/analyze.py), else None
    analysis: dict | None
    # set by `route` when the message is only the fact the assistant asked for ("1–3"): then `question`
    # becomes the previous user question. {"question", "fact", "text", "fields"}
    # (see app/chat/ai/facts.py resolve_fact_reply)
    fact_reply: dict | None
    # set by `clarify_fact`: the fact it asked for and the quick-reply chips offered with the question
    asked_fact: str | None
    quick_replies: list[str] | None
    # retrieved source chunks, numbered [1], [2]… in this order (see Passage); with reranking on, `retrieve`
    # puts the unfiltered candidates here and `rerank` replaces them with the reranked ones
    passages: list[dict]
    # set by `rerank` when it ran (RERANK_PROVIDER != none and there were passages): {"used", "provider",
    # "candidates", "kept", "dropped", "error", "latency_ms", "before", "after"}; before / after = the order
    # as [{"id", "title", "page", "vector_score", "rerank_score"}] (for run.py and the evaluation)
    rerank: dict | None
    answer: str
    # set by `answer`: how its context was built, numbers only (budget, estimated tokens of the system prompt,
    # question + passages and history, history kept / total, ...). For the trace (app/observability).
    context: dict | None
    # the label filter the search used: {"age_group": "toddler", "relaxed": bool} (relaxed = nothing was
    # found with it, so the search ran again without it); None = no filter (RETRIEVE_AGE_FILTER off / no age)
    retrieval_filter: dict | None
    # passages the answer actually cited, in the frontend Citation shape (see Citation)
    citations: list[dict]
    # "high" | "medium" | "low" | "none" | None, set by `output_check` (rules in ai/confidence.py; the
    # chat router computes it from the final state for paths that skip output_check)
    confidence: str | None
    status: Status | None
    # suggestion of human help, e.g. {"kind": "medical", "urgent": True}
    referral: dict | None
    # set by the guardrails node; never contains the user's text:
    # {"decision": "allow" | "block" | "emergency", "reason": GuardReason, "filters": ["PROMPT_ATTACK", ...]}
    guard: dict | None
    # "this result may need a human look" markers (see ReviewFlag). Nodes only APPEND (operator.add), and
    # a flag never changes what the user gets.
    review_flags: Annotated[list[str], operator.add]
    # {node: prompt version it used}, e.g. {"route": "v1", "answer": "v1"} (see app/chat/ai/prompt_files.py)
    prompt_versions: Annotated[dict[str, str], _merge]


class RouteInfo(TypedDict):
    intent: Literal["question", "small_talk", "about", "unclear", "off_topic", "forget_memory"]
    collection: str | None
    confidence: float
    topic: str  # short English label, e.g. "toddler sleep"
    medical: bool  # health/medicine related (not an emergency)


class Passage(TypedDict):
    """One retrieved chunk."""

    id: str
    text: str
    source_title: str
    author: str | None
    page: int | None
    collection: str
    url: str | None
    score: float  # vector relevance 0..1 from the Knowledge Base (never replaced by the rerank score)
    # set by ai/knowledge/rerank.py when reranking is on: the vector score again, and the reranker's score
    # (None when the vector-order fallback was used). Never sent to the frontend (not in Citation).
    vector_score: NotRequired[float]
    rerank_score: NotRequired[float | None]


class Citation(TypedDict):
    """Same shape as `Citation` in frontend/src/api/types.ts (camelCase on purpose)."""

    id: str
    sourceTitle: str
    author: str | None
    page: int | None
    collection: str
    url: str | None


GuardDecision = Literal["allow", "block", "emergency"]
GuardReason = Literal[
    "none", "invalid_input", "prompt_injection", "harmful", "denied_topic", "emergency", "guardrail_error"
]


def make_guard(
    decision: GuardDecision, reason: GuardReason = "none", filters: list[str] | None = None
) -> dict:
    return {"decision": decision, "reason": reason, "filters": filters or []}


# Why an answer may need a human review. Saved with the assistant message; only admins see them.
ReviewFlag = Literal[
    "guardrail_error",  # input guardrail call failed, the question was allowed (fail-open)
    "guardrail_blocked_harmful",  # input guardrail blocked as harmful (emergency check, crisis lines)
    "emergency_check_error",  # emergency check failed, treated as "not an emergency"
    "router_fallback",  # LLM router failed, keyword routing was used
    "router_low_confidence",  # router confidence < ROUTER_MIN_CONFIDENCE + 0.2
    "analysis_error",  # situation analysis failed or timed out; the question was answered without it
    "high_urgency",  # the analysis rated the situation as urgent (not an emergency); specialist suggested
    "asked_for_info",  # the assistant asked for a missing key fact (age / grade) instead of answering (info)
    "retrieval_error",  # Knowledge Base search failed (the user got "not covered")
    "retrieval_weak",  # best passage score < RETRIEVE_MIN_SCORE + 0.15
    "retrieval_query_truncated",  # long question: only its end was used as the search query (informational)
    "rerank_error",  # reranking failed (timeout / AWS error / bad response); the vector order was used
    "rerank_dropped_all",  # candidates found, none passed RERANK_MIN_SCORE (the user got "not covered")
    "no_citations",  # passages were given but the answer cites none
    "answer_truncated",  # the answer hit LLM_MAX_TOKENS and is cut off
    "language_mismatch",  # the answer seems to be in another language
    "output_blocked",  # the answer guardrail blocked the answer (fallback text shown)
    "output_guardrail_error",  # answer guardrail call failed, the answer was kept unchecked
    "emergency",  # the emergency message was shown
    "not_covered",  # the sources didn't cover the question (informational: alone it needs no review)
]
REVIEW_FLAGS: tuple[str, ...] = ReviewFlag.__args__  # type: ignore[attr-defined]
# flags that alone don't put a message in the review queue
INFO_FLAGS = frozenset({"not_covered", "retrieval_query_truncated", "asked_for_info"})


def needs_review(flags: list[str]) -> bool:
    return any(f not in INFO_FLAGS for f in flags)
