from typing import Literal, TypedDict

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
