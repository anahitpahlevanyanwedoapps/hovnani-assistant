"""DB access for user_memory. Every function takes the signed-in user's id: one user never sees another's.

An exact age grows with time (saved "4" a year ago is 5 now) and is dropped after MAX_CHILD_AGE. A range
chip ("3–6") can't grow, so it expires after RANGE_VALID_DAYS and the assistant asks again.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import UserMemory

MAX_CHILD_AGE = 18
RANGE_VALID_DAYS = 365
DAYS_PER_YEAR = 365.25


def _now() -> datetime:
    return datetime.now(UTC)


def current_facts(memory: UserMemory | None, now: datetime | None = None) -> dict | None:
    """The remembered age as it is today, or None when nothing is saved or it is too old to use:
    {"child_age": 5.2} or {"age_group": "preschool", "age_range": "3–6"}."""
    if memory is None:
        return None
    now = now or _now()
    updated = memory.updated_at if memory.updated_at.tzinfo else memory.updated_at.replace(tzinfo=UTC)
    days = max((now - updated).total_seconds() / 86400, 0)
    if memory.child_age is not None:
        age = round(memory.child_age + days / DAYS_PER_YEAR, 1)
        return {"child_age": age} if age <= MAX_CHILD_AGE else None
    if memory.age_group and days <= RANGE_VALID_DAYS:
        return {"age_group": memory.age_group, "age_range": memory.age_range}
    return None


async def get_memory(session: AsyncSession, user_id: uuid.UUID) -> UserMemory | None:
    return await session.get(UserMemory, user_id)


async def get_facts(session: AsyncSession, user_id: uuid.UUID) -> dict | None:
    return current_facts(await get_memory(session, user_id))


async def save_child_age(session: AsyncSession, user_id: uuid.UUID, facts: dict) -> None:
    """facts: {"child_age": 4.0} or {"age_group": "preschool", "age_range": "3–6"}. Replaces what was saved.
    The caller commits."""
    memory = await get_memory(session, user_id)
    if memory is None:
        memory = UserMemory(user_id=user_id)
        session.add(memory)
    memory.child_age = facts.get("child_age")
    memory.age_group = None if memory.child_age is not None else facts.get("age_group")
    memory.age_range = None if memory.child_age is not None else facts.get("age_range")
    memory.updated_at = _now()


async def clear_memory(session: AsyncSession, user_id: uuid.UUID) -> None:
    """The caller commits."""
    memory = await get_memory(session, user_id)
    if memory is not None:
        await session.delete(memory)
