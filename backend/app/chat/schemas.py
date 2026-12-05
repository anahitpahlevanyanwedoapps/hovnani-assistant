import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints
from pydantic.alias_generators import to_camel

MAX_MESSAGE_CHARS = 2000


class CamelModel(BaseModel):
    """JSON keys in camelCase (conversationId, createdAt…), like the rest of the API."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


class ConversationOut(CamelModel):
    id: uuid.UUID
    title: str | None
    created_at: datetime
    updated_at: datetime


class MessageOut(CamelModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    status: Literal["answered", "refused", "blocked"] | None = None
    citations: list[dict] | None = None
    referral: dict | None = None
    # assistant only: what the assistant understood from the question (see docs/api-contract.md)
    analysis: dict | None = None
    # assistant only: how well the sources support the answer (computed in code)
    confidence: Literal["high", "medium", "low", "none"] | None = None
    # assistant only, when it asked for a missing fact: which one, and the chips to offer
    asked_fact: Literal["child_age", "grade"] | None = None
    quick_replies: list[str] | None = None
    # assistant only: the signed-in user's own rating of this answer
    feedback: Literal["up", "down"] | None = None


class SendMessageIn(CamelModel):
    # omit to start a new conversation
    conversation_id: uuid.UUID | None = None
    content: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_MESSAGE_CHARS)
    ]
    # UI language; the answer is written in it
    language: Literal["hy", "en"] = "hy"


class SendMessageOut(CamelModel):
    conversation: ConversationOut
    user_message: MessageOut
    assistant_message: MessageOut
