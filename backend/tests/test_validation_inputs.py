"""Input validation for POST /api/chat/messages: what is accepted, what is rejected, and that a rejected
request saves nothing."""

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.main import app
from app.models import Conversation, Message
from tests.conftest import count_rows, send_message, sign_up


@pytest.mark.parametrize(
    "content",
    [
        pytest.param("", id="empty"),
        pytest.param("   ", id="spaces"),
        pytest.param(" \n\t \n", id="whitespace-mixed"),
        pytest.param("ա" * 2001, id="2001-chars"),
        pytest.param("  " + "ա" * 2001 + "  ", id="2001-chars-after-trim"),
    ],
)
async def test_invalid_content_is_422_and_saves_nothing(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession], content: str
) -> None:
    res = await send_message(user_client, content)
    assert res.status_code == 422
    assert await count_rows(session_maker, Conversation) == 0
    assert await count_rows(session_maker, Message) == 0


async def test_2000_chars_is_accepted(user_client: AsyncClient) -> None:
    res = await send_message(user_client, "ա" * 2000)
    assert res.status_code == 200, res.text
    assert len(res.json()["userMessage"]["content"]) == 2000


async def test_2000_chars_plus_surrounding_spaces_is_accepted(user_client: AsyncClient) -> None:
    res = await send_message(user_client, "   " + "ա" * 2000 + "   ")  # length is checked after trimming
    assert res.status_code == 200, res.text
    assert res.json()["userMessage"]["content"] == "ա" * 2000


@pytest.mark.parametrize("language", ["fr", "ru", "HY", "", None, 1, ["hy"]])
async def test_wrong_language_is_422(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession], language: object
) -> None:
    res = await send_message(user_client, "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել", language=language)
    assert res.status_code == 422
    assert await count_rows(session_maker, Message) == 0


@pytest.mark.parametrize("language", ["hy", "en"])
async def test_both_languages_are_accepted(user_client: AsyncClient, language: str) -> None:
    assert (
        await send_message(user_client, "How do I help my 2-year-old sleep?", language=language)
    ).status_code == 200


async def test_language_defaults_to_hy(user_client: AsyncClient) -> None:
    res = await user_client.post(
        "/api/chat/messages", json={"content": "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"}
    )
    assert res.status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({}, id="no-content"),
        pytest.param({"content": None}, id="content-null"),
        pytest.param({"content": 123}, id="content-number"),
        pytest.param({"content": "hi", "conversationId": "not-a-uuid"}, id="bad-conversation-id"),
    ],
)
async def test_malformed_body_is_422(user_client: AsyncClient, body: dict) -> None:
    assert (await user_client.post("/api/chat/messages", json=body)).status_code == 422


async def test_unknown_conversation_is_404_and_saves_nothing(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    res = await send_message(user_client, "hi", "00000000-0000-0000-0000-000000000000")
    assert res.status_code == 404
    assert res.json() == {"detail": "not_found"}
    assert await count_rows(session_maker, Message) == 0


async def test_other_users_conversation_is_404_and_untouched(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    conv_id = (await send_message(user_client, "private question")).json()["conversation"]["id"]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await sign_up(other, email="mallory@example.com")
        res = await send_message(other, "sneaky", conv_id)
        assert res.status_code == 404
        assert res.json() == {"detail": "not_found"}  # same answer as a missing id: nothing leaks

    assert await count_rows(session_maker, Message) == 2  # only the owner's question + answer


async def test_sending_requires_sign_in(client: AsyncClient) -> None:
    assert (await send_message(client, "hi")).status_code == 401
