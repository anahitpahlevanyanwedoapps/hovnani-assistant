import uuid
from datetime import UTC, datetime

from fastapi_users_db_sqlalchemy.generics import GUID, TIMESTAMPAware
from sqlalchemy import JSON, Boolean, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Trace(Base):
    """One traced chat request: what the AI graph did, how long each step took, tokens and estimated cost.

    Written by app/observability/store.py after every chat request (answered, failed, timed out or cancelled).
    Holds NO user text: the question and answer stay in `message`; `spans` has ids, numbers, flags and safe
    decision summaries only (app/observability/tracer.py). Admins read it through /api/admin/traces.
    Deleted with the user; the conversation / message links become NULL when those are deleted.
    Rows older than TRACE_RETENTION_DAYS are removed.
    """

    __tablename__ = "trace"

    id: Mapped[uuid.UUID] = mapped_column(GUID, primary_key=True, default=uuid.uuid4)
    # the HTTP request id (X-Request-ID); not unique, a client may send its own
    request_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMPAware(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID, ForeignKey("user.id", ondelete="CASCADE"), index=True
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID, ForeignKey("conversation.id", ondelete="SET NULL")
    )
    # the saved assistant answer (NULL when the request failed and nothing was saved)
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID, ForeignKey("message.id", ondelete="SET NULL"), index=True
    )
    # "ok" | "error" | "timeout" | "cancelled"
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    # API error code for failed requests: "llm_unavailable" | "llm_timeout"
    error_code: Mapped[str | None] = mapped_column(String(32))
    # the answer's status ("answered" | "refused" | "blocked"), route intent and collection
    status: Mapped[str | None] = mapped_column(String(16))
    route_intent: Mapped[str | None] = mapped_column(String(32))
    collection: Mapped[str | None] = mapped_column(String(64))
    path: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)  # node names in order
    review_flags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    prompt_versions: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    models: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    llm_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    # estimated USD (LLM_PRICES); cost_complete = every model call had a price and token counts
    cost_usd: Mapped[float | None] = mapped_column(Float)
    cost_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    spans: Mapped[list[dict]] = mapped_column(JSON, nullable=False, default=list)
