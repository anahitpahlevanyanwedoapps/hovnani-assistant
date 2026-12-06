import uuid
from datetime import UTC, datetime

from fastapi_users_db_sqlalchemy.generics import GUID, TIMESTAMPAware
from sqlalchemy import Float, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class UserMemory(Base):
    """What the assistant remembers about a user across conversations: for now only the child's age.

    One row per user (deleted with the user, ON DELETE CASCADE). Saved only when the parent answers the
    assistant's age question (app/memory/store.py). Never names, places, diagnoses or message text.
    """

    __tablename__ = "user_memory"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID, ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    # an exact age in years ("4", "8 ամսական"), or an age group + range chip ("3–6" -> preschool)
    child_age: Mapped[float | None] = mapped_column(Float)
    age_group: Mapped[str | None] = mapped_column(String(16))
    age_range: Mapped[str | None] = mapped_column(String(8))
    # when the age was given: an exact age grows with time, a range expires (app/memory/store.py)
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMPAware(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
