import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import StringConstraints, field_validator

from app.chat.schemas import CamelModel

MAX_COMMENT_CHARS = 500
MAX_NOTE_CHARS = 1000
PAGE_SIZE = 20

Rating = Literal["up", "down"]


def _blank_to_none(value: str | None) -> str | None:
    return value or None


class FeedbackIn(CamelModel):
    rating: Rating
    # optional, mostly with "down": what was wrong
    comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_COMMENT_CHARS)] | None = (
        None
    )

    _blank_comment = field_validator("comment")(_blank_to_none)


class FeedbackOut(CamelModel):
    message_id: uuid.UUID
    rating: Rating
    comment: str | None
    created_at: datetime


class ReviewFeedback(CamelModel):
    rating: Rating
    comment: str | None
    created_at: datetime


class ReviewItem(CamelModel):
    """One flagged assistant answer, for admins. The user is identified by id only (no email / name)."""

    id: uuid.UUID
    conversation_id: uuid.UUID
    user_id: uuid.UUID
    created_at: datetime
    # the user question right before this answer (None if it can't be found)
    question: str | None
    answer: str
    status: str | None
    collection: str | None
    citations: list[dict]
    referral: dict | None
    flags: list[str]
    needs_review: bool
    reviewed_at: datetime | None
    reviewed_by: uuid.UUID | None
    review_note: str | None
    feedback: ReviewFeedback | None
    # the trace of the request that produced this answer (GET /api/admin/traces/{id}); None for answers
    # saved before tracing existed or when saving the trace failed
    trace_id: uuid.UUID | None = None


class ReviewPage(CamelModel):
    items: list[ReviewItem]
    total: int
    page: int
    page_size: int


class MarkReviewedIn(CamelModel):
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_NOTE_CHARS)] | None = None

    _blank_note = field_validator("note")(_blank_to_none)
