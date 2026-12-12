from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import AccessToken, User

EMAIL = "anna@example.com"
PASSWORD = "correct-horse-1"


async def register(client: AsyncClient, **overrides) -> dict:
    body = {"email": EMAIL, "password": PASSWORD, "name": "Anna"} | overrides
    res = await client.post("/api/auth/register", json=body)
    assert res.status_code == 201, res.text
    return res.json()


async def login(client: AsyncClient, email: str = EMAIL, password: str = PASSWORD):
    return await client.post("/api/auth/login", data={"username": email, "password": password})


async def test_register_login_me_logout(client: AsyncClient) -> None:
    user = await register(client)
    assert user["email"] == EMAIL
    assert user["name"] == "Anna"
    assert "hashed_password" not in user and "password" not in user
    assert {"id", "isActive", "isSuperuser", "isVerified", "createdAt"} <= user.keys()

    # registering does not sign you in
    assert (await client.get("/api/users/me")).status_code == 401

    res = await login(client)
    assert res.status_code == 204
    set_cookie = res.headers["set-cookie"]
    assert set_cookie.startswith("session=")
    assert "HttpOnly" in set_cookie
    assert "SameSite=strict" in set_cookie
    assert "Max-Age=604800" in set_cookie
    assert "Secure" not in set_cookie  # COOKIE_SECURE=false in tests
    token = client.cookies["session"]

    me = await client.get("/api/users/me")
    assert me.status_code == 200
    assert me.json()["email"] == EMAIL
    assert me.json()["name"] == "Anna"

    assert (await client.post("/api/auth/logout")).status_code == 204
    assert (await client.get("/api/users/me")).status_code == 401

    # the session is gone server-side too: replaying the old cookie value doesn't work
    client.cookies.set("session", token)
    assert (await client.get("/api/users/me")).status_code == 401


async def test_logout_deletes_session_row(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    await register(client)
    await login(client)

    async def count() -> int:
        async with session_maker() as s:
            return (await s.execute(select(func.count()).select_from(AccessToken))).scalar_one()

    assert await count() == 1
    await client.post("/api/auth/logout")
    assert await count() == 0


async def test_duplicate_email(client: AsyncClient) -> None:
    await register(client)
    res = await client.post(
        "/api/auth/register", json={"email": EMAIL.upper(), "password": PASSWORD, "name": "Other"}
    )
    assert res.status_code == 400
    assert res.json()["detail"] == "REGISTER_USER_ALREADY_EXISTS"


async def test_wrong_password(client: AsyncClient) -> None:
    await register(client)
    res = await login(client, password="wrong-password")
    assert res.status_code == 400
    assert res.json()["detail"] == "LOGIN_BAD_CREDENTIALS"
    assert "session" not in client.cookies


async def test_unknown_email_same_error(client: AsyncClient) -> None:
    res = await login(client, email="nobody@example.com")
    assert res.status_code == 400
    assert res.json()["detail"] == "LOGIN_BAD_CREDENTIALS"


async def test_short_password_rejected(client: AsyncClient) -> None:
    res = await client.post(
        "/api/auth/register", json={"email": EMAIL, "password": "1234567", "name": "Anna"}
    )
    assert res.status_code == 400
    assert res.json()["detail"]["code"] == "REGISTER_INVALID_PASSWORD"


async def test_name_required(client: AsyncClient) -> None:
    for body in (
        {"email": EMAIL, "password": PASSWORD},
        {"email": EMAIL, "password": PASSWORD, "name": "  "},
    ):
        assert (await client.post("/api/auth/register", json=body)).status_code == 422


async def test_password_stored_hashed(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    await register(client)
    async with session_maker() as s:
        user = (await s.execute(select(User))).scalar_one()
    assert user.hashed_password != PASSWORD
    assert PASSWORD not in user.hashed_password
    assert user.hashed_password.startswith("$argon2")


async def test_cannot_set_privileged_flags(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    user = await register(client, is_superuser=True, is_verified=True, is_active=False, isSuperuser=True)
    assert user["isSuperuser"] is False
    assert user["isVerified"] is False
    assert user["isActive"] is True
    async with session_maker() as s:
        row = (await s.execute(select(User))).scalar_one()
    assert (row.is_superuser, row.is_verified, row.is_active) == (False, False, True)


async def test_only_expected_routes_mounted(client: AsyncClient) -> None:
    paths = set((await client.get("/api/openapi.json")).json()["paths"])
    assert paths == {
        "/api/health",
        "/api/auth/login",
        "/api/auth/logout",
        "/api/auth/register",
        "/api/users/me",
        "/api/users/me/memory",
        "/api/conversations",
        "/api/conversations/{conversation_id}",
        "/api/conversations/{conversation_id}/messages",
        "/api/chat/messages",
        "/api/messages/{message_id}/feedback",
        "/api/admin/review",
        "/api/admin/review/{message_id}",
        "/api/admin/traces",
        "/api/admin/traces/{trace_id}",
        "/api/ingest/documents/text",
        "/api/ingest/documents/file",
        "/api/ingest/documents/{source_app}/{source_id}",
        "/api/ingest/documents/{source_app}/{source_id}/chunks",
        "/api/ingest/documents/{source_app}/{source_id}/archive",
        "/api/ingest/documents/{source_app}/{source_id}/restore",
    }
