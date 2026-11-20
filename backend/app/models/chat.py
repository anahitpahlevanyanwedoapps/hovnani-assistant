import uuid
from datetime import UTC, datetime

from fastapi_users_db_sqlalchemy.generics import GUID, TIMESTAMPAware
from sqlalchemy import JSON, ForeignKey, String, Text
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
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMPAware(timezone=True), nullable=False, default=_now, index=True
    )

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
