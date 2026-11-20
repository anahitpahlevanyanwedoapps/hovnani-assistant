from typing import Literal, TypedDict

Language = Literal["hy", "en"]
Status = Literal["answered", "refused", "blocked"]


class ChatState(TypedDict, total=False):
    """Everything the graph knows about one question. Nodes return only the keys they change."""

    question: str
    # earlier turns, oldest first: [{"role": "user" | "assistant", "content": "..."}]
    history: list[dict]
    language: Language
    # knowledge collection picked by `route`, e.g. "parenting", "school", "faith"
    collection: str | None
    # retrieved source chunks, e.g. {"text", "source_title", "author", "page", "url"}
    passages: list[dict]
    answer: str
    citations: list[dict]
    status: Status | None
    # suggestion of human help, e.g. {"kind": "medical", "urgent": True}
    referral: dict | None
    # set by the guardrails node; never contains the user's text:
    # {"decision": "allow" | "block" | "emergency", "reason": GuardReason, "filters": ["PROMPT_ATTACK", ...]}
    guard: dict | None


GuardDecision = Literal["allow", "block", "emergency"]
GuardReason = Literal[
    "none", "invalid_input", "prompt_injection", "harmful", "denied_topic", "emergency", "guardrail_error"
]


def make_guard(
    decision: GuardDecision, reason: GuardReason = "none", filters: list[str] | None = None
) -> dict:
    return {"decision": decision, "reason": reason, "filters": filters or []}
