"""The first admin from ADMIN_EMAIL / ADMIN_PASSWORD (app/auth/bootstrap.py)."""

import pytest
from httpx import AsyncClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.bootstrap import ensure_admin
from app.core.settings import Settings, get_settings
from app.models import User
from tests.conftest import count_rows, sign_up

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "a-long-admin-password-1"  # noqa: S105


@pytest.fixture
def admin_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "admin_email", ADMIN_EMAIL)
    monkeypatch.setattr(settings, "admin_password", SecretStr(ADMIN_PASSWORD))


async def user_by_email(session_maker: async_sessionmaker[AsyncSession], email: str) -> User:
    async with session_maker() as s:
        return (await s.execute(select(User).where(User.email == email))).scalar_one()


async def test_nothing_happens_without_admin_email(
    session_maker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "admin_email", "")  # whatever the local backend/.env says
    assert await ensure_admin(session_maker) == "disabled"
    assert await count_rows(session_maker, User) == 0


@pytest.mark.usefixtures("admin_settings")
async def test_admin_is_created_once_and_can_log_in_and_open_admin_pages(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    assert await ensure_admin(session_maker) == "created"
    assert await ensure_admin(session_maker) == "exists"  # every later start
    assert await count_rows(session_maker, User) == 1
    user = await user_by_email(session_maker, ADMIN_EMAIL)
    assert (user.is_superuser, user.is_active, user.is_verified) == (True, True, True)
    assert user.hashed_password != ADMIN_PASSWORD

    res = await client.post("/api/auth/login", data={"username": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert res.status_code == 204
    assert (await client.get("/api/admin/review")).status_code == 200
    assert (await client.get("/api/admin/traces")).status_code == 200


@pytest.mark.usefixtures("admin_settings")
async def test_an_existing_account_is_made_admin_and_keeps_its_password(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    await sign_up(client, email=ADMIN_EMAIL, password="own-password-123")  # noqa: S106
    before = (await user_by_email(session_maker, ADMIN_EMAIL)).hashed_password

    assert await ensure_admin(session_maker) == "promoted"
    user = await user_by_email(session_maker, ADMIN_EMAIL)
    assert user.is_superuser is True
    assert user.hashed_password == before


@pytest.mark.parametrize("password", ["", "short-pass1"])
def test_admin_email_needs_a_long_password(password: str) -> None:
    with pytest.raises(ValidationError, match="ADMIN_PASSWORD"):
        Settings(admin_email=ADMIN_EMAIL, admin_password=SecretStr(password))  # type: ignore[call-arg]


def test_admin_password_is_never_shown_in_settings() -> None:
    settings = Settings(admin_email=ADMIN_EMAIL, admin_password=SecretStr(ADMIN_PASSWORD))  # type: ignore[call-arg]
    assert ADMIN_PASSWORD not in repr(settings)
