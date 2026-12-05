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
os.environ["RERANK_PROVIDER"] = "none"

from collections.abc import AsyncIterator  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core.db import create_engine, get_async_session, get_session_maker  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402


@pytest.fixture(autouse=True)
def no_aws_analysis(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests that switch ROUTER_PROVIDER to "llm" (to test the router) would also send the situation analysis
    to Bedrock. Use the fake analysis there instead; a test can still monkeypatch `_llm_analyze` itself."""
    from app.chat.ai.nodes import analyze as analyze_node

    async def fake_llm_analyze(question: str, history: list[dict], language: str):
        return analyze_node.fake_analyze(question, history)

    monkeypatch.setattr(analyze_node, "_llm_analyze", fake_llm_analyze)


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


@pytest.fixture
def storage_dir(tmp_path: Path) -> Path:
    """Ingestion storage for one test (never backend/data/)."""
    return tmp_path / "ingest"


@pytest.fixture
async def ingest(client: AsyncClient, storage_dir: Path) -> AsyncClient:
    """`client` with ingestion storage in a temp dir."""
    from app.ingestion.storage import LocalStorage, get_storage

    app.dependency_overrides[get_storage] = lambda: LocalStorage(storage_dir)
    return client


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


# ---------- shared helpers for the validation / edge-case tests ----------


async def send_message(
    client: AsyncClient, content: str, conversation_id: str | None = None, language: object = "hy"
):
    """POST /api/chat/messages; returns the raw response."""
    body: dict = {"content": content, "language": language}
    if conversation_id:
        body["conversationId"] = conversation_id
    return await client.post("/api/chat/messages", json=body)


async def count_rows(session_maker: async_sessionmaker[AsyncSession], model) -> int:
    from sqlalchemy import func, select

    async with session_maker() as s:
        return (await s.execute(select(func.count()).select_from(model))).scalar_one()


async def make_admin(session_maker: async_sessionmaker[AsyncSession], email: str) -> None:
    from sqlalchemy import update

    from app.models import User

    async with session_maker() as s:
        await s.execute(update(User).where(User.email == email).values(is_superuser=True))
        await s.commit()


async def run_graph(state: dict) -> tuple[list[str], dict]:
    """Run the real graph once; return the visited node names (in order) and the final state."""
    from app.chat.ai.graph import graph

    visited: list[str] = []
    final: dict = {}
    async for mode, chunk in graph.astream(state, stream_mode=["updates", "values"]):
        if mode == "updates":
            visited.extend(chunk.keys())
        else:
            final = chunk
    return visited, final


class FakeLLM:
    """Stands in for the answer model: always replies `text` (or raises `error`). Records each call."""

    def __init__(self, text: str = "", error: Exception | None = None) -> None:
        self.text = text
        self.error = error
        self.calls = 0

    async def ainvoke(self, messages):
        from langchain_core.messages import AIMessage

        self.calls += 1
        if self.error:
            raise self.error
        return AIMessage(content=self.text)


def forbid_answer_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make any call to the answer model fail the test."""
    from app.chat.ai.nodes import answer as answer_node

    def no_llm():
        raise AssertionError("the answer model must not be called on this path")

    monkeypatch.setattr(answer_node, "get_llm", no_llm)
