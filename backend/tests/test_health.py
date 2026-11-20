from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def test_health(client: AsyncClient) -> None:
    res = await client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


async def test_sqlite_foreign_keys_enabled(session_maker: async_sessionmaker[AsyncSession]) -> None:
    async with session_maker() as session:
        assert (await session.execute(text("PRAGMA foreign_keys"))).scalar_one() == 1
