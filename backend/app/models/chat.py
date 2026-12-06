import uuid
from datetime import UTC, datetime

from fastapi_users_db_sqlalchemy.generics import GUID, TIMESTAMPAware
from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, Text, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


def _now() -> datetime:
    return datetime.now(UTC)


class Conversation(Base):
    """One chat thread of one user. Deleting the user deletes their conversations (ON DELETE CASCADE)."""

    __tablename__ = "conversation"

    id: Mapped[uuid.UUID] = mapped_column(GUID, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # first 60 chars of the first question
    title: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(TIMESTAMPAware(timezone=True), nullable=False, default=_now)
    # bumped on every new message; the sidebar sorts by it
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMPAware(timezone=True), nullable=False, default=_now, index=True
    )

    # Running summary of the OLDEST messages, the ones that no longer fit in the history window the AI graph
    # gets (app/chat/summaries.py). summary_count = how many of the oldest messages it covers. Never shown
    # to the user; deleted with the conversation.
    summary: Mapped[str | None] = mapped_column(Text)
    summary_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", passive_deletes=True
    )


class Message(Base):
    """One question (role "user") or answer (role "assistant")."""

    __tablename__ = "message"

    id: Mapped[uuid.UUID] = mapped_column(GUID, primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        GUID, ForeignKey("conversation.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # "user" | "assistant"
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # assistant only: "answered" | "refused" | "blocked"
    status: Mapped[str | None] = mapped_column(String(16))
    # assistant only: [{sourceTitle, author, page, collection, url}] and {kind, urgent}
    citations: Mapped[list[dict] | None] = mapped_column(JSON)
    referral: Mapped[dict | None] = mapped_column(JSON)
    # assistant only: the situation analysis of the question (app/chat/ai/nodes/analyze.py) and how well the
    # sources support the answer: "high" | "medium" | "low" | "none" | None (app/chat/ai/confidence.py)
    analysis: Mapped[dict | None] = mapped_column(JSON)
    confidence: Mapped[str | None] = mapped_column(String(8))
    # assistant only, when it asked for a missing key fact: "child_age" | "grade", and the chips offered.
    # The chat router passes asked_fact to the graph with the history, so the same fact is asked only once.
    asked_fact: Mapped[str | None] = mapped_column(String(16))
    quick_replies: Mapped[list[str] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMPAware(timezone=True), nullable=False, default=_now, index=True
    )

    # --- review (assistant only; never shown to normal users) ---
    # collection the router picked (None = no collection), for the review page
    collection: Mapped[str | None] = mapped_column(String(40))
    # ReviewFlag values from the graph (app/chat/ai/state.py)
    review_flags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    # true when a flag other than "not_covered" is set, or the user rated the answer "down"
    needs_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false(), index=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(TIMESTAMPAware(timezone=True))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        GUID, ForeignKey("user.id", ondelete="SET NULL", name="fk_message_reviewed_by_user")
    )
    review_note: Mapped[str | None] = mapped_column(Text)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
