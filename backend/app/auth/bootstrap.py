"""The first admin: created at startup from ADMIN_EMAIL / ADMIN_PASSWORD (both from settings, never in code).

- No account with ADMIN_EMAIL -> create it through FastAPI Users (same hashing as registration) and make
  it an active, verified superuser.
- The account exists -> make sure it is an active superuser. Its password is NEVER changed.
- ADMIN_EMAIL empty -> nothing happens (more admins: `uv run python -m app.cli make-admin <email>`).

Runs from the app lifespan (app/main.py). A failure is logged and the app still starts.
"""

import logging

from fastapi_users.exceptions import UserNotExists
from fastapi_users_db_sqlalchemy import SQLAlchemyUserDatabase
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.manager import UserManager
from app.auth.schemas import UserCreate
from app.core.settings import get_settings
from app.models import User

log = logging.getLogger(__name__)


async def ensure_admin(sessions: async_sessionmaker[AsyncSession]) -> str:
    """Returns what happened: "disabled" | "created" | "promoted" | "exists" (logged without the email)."""
    settings = get_settings()
    email = settings.admin_email.strip()
    if not email:
        return "disabled"
    async with sessions() as session:
        user_db = SQLAlchemyUserDatabase(session, User)
        manager = UserManager(user_db)
        try:
            user = await manager.get_by_email(email)  # case-insensitive
        except UserNotExists:
            user = await manager.create(
                UserCreate(
                    email=email, password=settings.admin_password.get_secret_value(), name=settings.admin_name
                )
            )
            await user_db.update(user, {"is_superuser": True, "is_verified": True, "is_active": True})
            log.info("First admin account created (user id %s)", user.id)
            return "created"
        if user.is_superuser and user.is_active:
            return "exists"
        await user_db.update(user, {"is_superuser": True, "is_active": True})
        log.info("ADMIN_EMAIL account made admin (user id %s); its password was not changed", user.id)
        return "promoted"


async def ensure_admin_safely(sessions: async_sessionmaker[AsyncSession]) -> None:
    try:
        await ensure_admin(sessions)
    except Exception:
        log.exception("Could not create the first admin (ADMIN_EMAIL); is the database migrated?")
