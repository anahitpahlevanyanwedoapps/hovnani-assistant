import uuid
from datetime import datetime

from app.chat.schemas import CamelModel

PAGE_SIZE = 50


class TraceSummary(CamelModel):
    """One row of the traces list (no spans)."""

    id: uuid.UUID
    request_id: str
    created_at: datetime
    user_id: uuid.UUID | None
    conversation_id: uuid.UUID | None
    message_id: uuid.UUID | None
    outcome: str
    error_code: str | None
    status: str | None
    route_intent: str | None
    collection: str | None
    path: list[str]
    review_flags: list[str]
    models: list[str]
    llm_calls: int
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None
    cost_complete: bool
    duration_ms: int


class TraceDetail(TraceSummary):
    prompt_versions: dict[str, str]
    # [{id, parent, kind: "node" | "llm", name, start_ms, duration_ms, status, error, ...}]
    # node: flags, details; llm: node, model, input_tokens, output_tokens, cost_usd, stop_reason.
    # Span fields stay snake_case (stored JSON, passed through as is).
    spans: list[dict]


class TracePage(CamelModel):
    items: list[TraceSummary]
    total: int
    page: int
    page_size: int
