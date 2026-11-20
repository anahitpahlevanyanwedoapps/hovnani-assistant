"""User storage + rules: how users are loaded/saved and what a valid password is."""

import uuid
from collections.abc import AsyncIterator

from fastapi import Depends
from fastapi_users import BaseUserManager, InvalidPasswordException, UUIDIDMixin
from fastapi_users_db_sqlalchemy import SQLAlchemyUserDatabase
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.schemas import UserCreate
from app.core.db import get_async_session
from app.core.settings import get_settings
from app.models import User

PASSWORD_MIN_LENGTH = 8


class UserManager(UUIDIDMixin, BaseUserManager[User, uuid.UUID]):
    # Required by the library; only used by verify/reset flows, which are not mounted.
    reset_password_token_secret = get_settings().secret_key
    verification_token_secret = get_settings().secret_key

    async def validate_password(self, password: str, user: UserCreate | User) -> None:
        if len(password) < PASSWORD_MIN_LENGTH:
            raise InvalidPasswordException(
                reason=f"Password should be at least {PASSWORD_MIN_LENGTH} characters"
            )


async def get_user_db(
    session: AsyncSession = Depends(get_async_session),
) -> AsyncIterator[SQLAlchemyUserDatabase]:
    yield SQLAlchemyUserDatabase(session, User)


async def get_user_manager(
    user_db: SQLAlchemyUserDatabase = Depends(get_user_db),
) -> AsyncIterator[UserManager]:
    yield UserManager(user_db)
