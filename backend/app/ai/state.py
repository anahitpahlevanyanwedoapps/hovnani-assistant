import operator
from typing import Annotated, Literal, TypedDict


def _merge(old: dict | None, new: dict | None) -> dict:
    """Reducer for dict keys: later nodes add entries."""
    return {**(old or {}), **(new or {})}


Language = Literal["hy", "en"]
Status = Literal["answered", "refused", "blocked"]


class ChatState(TypedDict, total=False):
    """Everything the graph knows about one question. Nodes return only the keys they change."""

    question: str
    # earlier turns, oldest first: [{"role": "user" | "assistant", "content": "..."}]
    history: list[dict]
    language: Language
    # set by `route`: {"intent", "collection", "confidence", "topic", "medical"} (see RouteInfo)
    route: dict | None
    # knowledge collection picked by `route` (a slug from collections.yaml), None = no fitting collection
    collection: str | None
    # retrieved source chunks, numbered [1], [2]… in this order (see Passage)
    passages: list[dict]
    answer: str
    # passages the answer actually cited, in the frontend Citation shape (see Citation)
    citations: list[dict]
    status: Status | None
    # suggestion of human help, e.g. {"kind": "medical", "urgent": True}
    referral: dict | None
    # set by the guardrails node; never contains the user's text:
    # {"decision": "allow" | "block" | "emergency", "reason": GuardReason, "filters": ["PROMPT_ATTACK", ...]}
    guard: dict | None
    # "this result may need a human look" markers (see ReviewFlag). Nodes only APPEND (operator.add), and
    # a flag never changes what the user gets.
    review_flags: Annotated[list[str], operator.add]
    # {node: prompt version it used}, e.g. {"route": "v1", "answer": "v1"} (see app/ai/prompt_files.py)
    prompt_versions: Annotated[dict[str, str], _merge]


class RouteInfo(TypedDict):
    intent: Literal["question", "small_talk", "about", "unclear", "off_topic"]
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
    score: float  # relevance 0..1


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
    "retrieval_error",  # Knowledge Base search failed (the user got "not covered")
    "retrieval_weak",  # best passage score < RETRIEVE_MIN_SCORE + 0.15
    "retrieval_query_truncated",  # long question: only its end was used as the search query (informational)
    "no_citations",  # passages were given but the answer cites none
    "language_mismatch",  # the answer seems to be in another language
    "output_blocked",  # the answer guardrail blocked the answer (fallback text shown)
    "output_guardrail_error",  # answer guardrail call failed, the answer was kept unchecked
    "emergency",  # the emergency message was shown
    "not_covered",  # the sources didn't cover the question (informational: alone it needs no review)
]
REVIEW_FLAGS: tuple[str, ...] = ReviewFlag.__args__  # type: ignore[attr-defined]
# flags that alone don't put a message in the review queue
INFO_FLAGS = frozenset({"not_covered", "retrieval_query_truncated"})


def needs_review(flags: list[str]) -> bool:
    return any(f not in INFO_FLAGS for f in flags)
