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
