import os

# Must be set before anything imports app.settings / app.db.
os.environ["SECRET_KEY"] = "test-secret-key-that-is-at-least-32-characters-long"
os.environ["DATABASE_URL"] = "sqlite+aiosqlite://"  # in-memory
os.environ["COOKIE_SECURE"] = "false"
# tests never call AWS, whatever backend/.env says
os.environ["LLM_PROVIDER"] = "fake"
os.environ["GUARDRAIL_PROVIDER"] = "none"
os.environ["EMERGENCY_PROVIDER"] = "fake"
os.environ["ROUTER_PROVIDER"] = "fake"
os.environ["KNOWLEDGE_PROVIDER"] = "fake"

from collections.abc import AsyncIterator  # noqa: E402

import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core.db import create_engine, get_async_session, get_session_maker  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402


@pytest.fixture
async def session_maker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """A fresh in-memory database per test. StaticPool = every session shares the one connection."""
    engine = create_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def client(session_maker: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncClient]:
    async def override_session() -> AsyncIterator[AsyncSession]:
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = override_session
    app.dependency_overrides[get_session_maker] = lambda: session_maker
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


TEST_PASSWORD = "correct-horse-1"  # noqa: S105


async def sign_up(
    client: AsyncClient, email: str = "anna@example.com", password: str = TEST_PASSWORD
) -> None:
    """Register + log in; afterwards `client` carries the session cookie."""
    res = await client.post("/api/auth/register", json={"email": email, "password": password, "name": "Anna"})
    assert res.status_code == 201, res.text
    res = await client.post("/api/auth/login", data={"username": email, "password": password})
    assert res.status_code == 204, res.text


@pytest.fixture
async def user_client(client: AsyncClient) -> AsyncClient:
    """`client`, already signed in as anna@example.com."""
    await sign_up(client)
    return client
