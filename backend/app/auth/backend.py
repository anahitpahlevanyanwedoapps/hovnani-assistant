"""How a signed-in browser is recognised.

Session = opaque random token in an httponly cookie "session"; the token row lives in SQLite (accesstoken),
so logout deletes it and the session is really over.
"""

import uuid
from collections.abc import AsyncIterator

from fastapi import Depends
from fastapi_users import FastAPIUsers
from fastapi_users.authentication import AuthenticationBackend, CookieTransport
from fastapi_users.authentication.strategy.db import AccessTokenDatabase, DatabaseStrategy
from fastapi_users_db_sqlalchemy.access_token import SQLAlchemyAccessTokenDatabase
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.manager import get_user_manager
from app.core.db import get_async_session
from app.core.settings import get_settings
from app.models import AccessToken, User

SESSION_LIFETIME_SECONDS = 7 * 24 * 60 * 60  # 7 days

cookie_transport = CookieTransport(
    cookie_name="session",
    cookie_max_age=SESSION_LIFETIME_SECONDS,
    cookie_secure=get_settings().cookie_secure,
    cookie_httponly=True,
    cookie_samesite="strict",
)


async def get_access_token_db(
    session: AsyncSession = Depends(get_async_session),
) -> AsyncIterator[SQLAlchemyAccessTokenDatabase[AccessToken]]:
    yield SQLAlchemyAccessTokenDatabase(session, AccessToken)


def get_database_strategy(
    access_token_db: AccessTokenDatabase[AccessToken] = Depends(get_access_token_db),
) -> DatabaseStrategy:
    return DatabaseStrategy(access_token_db, lifetime_seconds=SESSION_LIFETIME_SECONDS)


auth_backend = AuthenticationBackend(
    name="cookie", transport=cookie_transport, get_strategy=get_database_strategy
)

fastapi_users = FastAPIUsers[User, uuid.UUID](get_user_manager, [auth_backend])

# Use as a dependency in any protected route: `user: User = Depends(current_active_user)`
current_active_user = fastapi_users.current_user(active=True)
# Admin routes: 401 without a session, 403 for a signed-in user who isn't a superuser
current_superuser = fastapi_users.current_user(active=True, superuser=True)
