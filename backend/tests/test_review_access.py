"""needs_review through the real graph, who may give feedback, and who may use the admin review endpoints."""

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.main import app
from app.models import Message, MessageFeedback, User
from tests.conftest import count_rows, make_admin, send_message, sign_up

MISSING = "00000000-0000-0000-0000-000000000000"


async def stored(session_maker: async_sessionmaker[AsyncSession], message_id: str) -> Message:
    async with session_maker() as s:
        return (await s.execute(select(Message).where(Message.id == uuid.UUID(message_id)))).scalar_one()


async def ask(client: AsyncClient, question: str, language: str = "hy") -> dict:
    res = await send_message(client, question, language=language)
    assert res.status_code == 200, res.text
    return res.json()


# ---------- needs_review (real graph, fake providers) ----------


@pytest.mark.parametrize(
    ("question", "language", "flags", "expected"),
    [
        pytest.param("Ինչպե՞ս օգնել 2 տարեկան երեխային քնել", "hy", [], False, id="normal-answer"),
        pytest.param("Երեխաս չի ուզում դպրոց գնալ", "hy", ["not_covered"], False, id="not-covered-alone"),
        pytest.param("My child is not breathing", "en", ["emergency"], True, id="emergency"),
        pytest.param("Բարև", "hy", [], False, id="greeting"),
    ],
)
async def test_needs_review_from_graph_flags(
    user_client: AsyncClient,
    session_maker: async_sessionmaker[AsyncSession],
    question: str,
    language: str,
    flags: list[str],
    expected: bool,
) -> None:
    answer_id = (await ask(user_client, question, language))["assistantMessage"]["id"]
    row = await stored(session_maker, answer_id)
    assert row.review_flags == flags
    assert row.needs_review is expected
    assert row.reviewed_at is None


async def test_down_rating_sets_needs_review_even_without_flags(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    answer_id = (await ask(user_client, "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"))["assistantMessage"]["id"]
    assert (await stored(session_maker, answer_id)).needs_review is False
    res = await user_client.post(f"/api/messages/{answer_id}/feedback", json={"rating": "down"})
    assert res.status_code == 200
    assert res.json()["comment"] is None
    assert (await stored(session_maker, answer_id)).needs_review is True


async def test_up_rating_never_clears_a_flag(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    answer_id = (await ask(user_client, "My child is not breathing", "en"))["assistantMessage"]["id"]
    await user_client.post(f"/api/messages/{answer_id}/feedback", json={"rating": "down"})
    await user_client.post(f"/api/messages/{answer_id}/feedback", json={"rating": "up"})
    assert (await stored(session_maker, answer_id)).needs_review is True  # the emergency flag keeps it


async def test_feedback_is_upserted_one_row_per_user(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    answer_id = (await ask(user_client, "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"))["assistantMessage"]["id"]
    for rating in ("up", "down", "down", "up"):
        assert (
            await user_client.post(f"/api/messages/{answer_id}/feedback", json={"rating": rating})
        ).status_code == 200
    assert await count_rows(session_maker, MessageFeedback) == 1


async def test_deleting_the_conversation_deletes_its_feedback(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    data = await ask(user_client, "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել")
    await user_client.post(
        f"/api/messages/{data['assistantMessage']['id']}/feedback", json={"rating": "down"}
    )
    assert (await user_client.delete(f"/api/conversations/{data['conversation']['id']}")).status_code == 204
    assert await count_rows(session_maker, MessageFeedback) == 0


# ---------- feedback: owner only, assistant messages only, valid body ----------


async def test_feedback_only_by_the_conversation_owner(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    answer_id = (await ask(user_client, "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"))["assistantMessage"]["id"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await sign_up(other, email="mallory@example.com")
        res = await other.post(f"/api/messages/{answer_id}/feedback", json={"rating": "down"})
        assert res.status_code == 404
        assert res.json() == {"detail": "not_found"}
    assert await count_rows(session_maker, MessageFeedback) == 0
    assert (await stored(session_maker, answer_id)).needs_review is False


async def test_feedback_only_on_assistant_messages(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    question_id = (await ask(user_client, "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"))["userMessage"]["id"]
    res = await user_client.post(f"/api/messages/{question_id}/feedback", json={"rating": "up"})
    assert res.status_code == 400
    assert res.json() == {"detail": "not_an_answer"}
    assert await count_rows(session_maker, MessageFeedback) == 0


async def test_feedback_on_unknown_message_is_404(user_client: AsyncClient) -> None:
    assert (
        await user_client.post(f"/api/messages/{MISSING}/feedback", json={"rating": "up"})
    ).status_code == 404


async def test_feedback_requires_sign_in(client: AsyncClient) -> None:
    assert (await client.post(f"/api/messages/{MISSING}/feedback", json={"rating": "up"})).status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({}, id="no-rating"),
        pytest.param({"rating": "meh"}, id="unknown-rating"),
        pytest.param({"rating": "UP"}, id="wrong-case"),
        pytest.param({"rating": "down", "comment": "x" * 501}, id="comment-501"),
    ],
)
async def test_invalid_feedback_is_422(user_client: AsyncClient, body: dict) -> None:
    answer_id = (await ask(user_client, "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"))["assistantMessage"]["id"]
    assert (await user_client.post(f"/api/messages/{answer_id}/feedback", json=body)).status_code == 422


async def test_comment_of_500_chars_and_blank_comment(user_client: AsyncClient) -> None:
    answer_id = (await ask(user_client, "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"))["assistantMessage"]["id"]
    url = f"/api/messages/{answer_id}/feedback"
    res = await user_client.post(url, json={"rating": "down", "comment": "ա" * 500})
    assert res.status_code == 200
    assert len(res.json()["comment"]) == 500
    res = await user_client.post(url, json={"rating": "down", "comment": "   "})
    assert res.json()["comment"] is None


async def test_own_rating_is_returned_with_the_messages(user_client: AsyncClient) -> None:
    data = await ask(user_client, "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել")
    await user_client.post(
        f"/api/messages/{data['assistantMessage']['id']}/feedback", json={"rating": "down"}
    )
    msgs = (await user_client.get(f"/api/conversations/{data['conversation']['id']}/messages")).json()
    assert [m["feedback"] for m in msgs] == [None, "down"]
    assert all("reviewFlags" not in m and "needsReview" not in m and "reviewNote" not in m for m in msgs)


# ---------- admin endpoints ----------


async def test_admin_endpoints_need_a_session(client: AsyncClient) -> None:
    assert (await client.get("/api/admin/review")).status_code == 401
    assert (await client.post(f"/api/admin/review/{MISSING}", json={})).status_code == 401


async def test_admin_endpoints_are_403_for_normal_users(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    answer_id = (await ask(user_client, "My child is not breathing", "en"))["assistantMessage"]["id"]
    assert (await user_client.get("/api/admin/review")).status_code == 403
    assert (await user_client.get("/api/admin/review", params={"status": "reviewed"})).status_code == 403
    assert (await user_client.post(f"/api/admin/review/{answer_id}", json={"note": "x"})).status_code == 403
    assert (await stored(session_maker, answer_id)).reviewed_at is None


async def test_superuser_can_list_and_mark_reviewed(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    answer_id = (await ask(user_client, "My child is not breathing", "en"))["assistantMessage"]["id"]
    await ask(user_client, "Երեխաս չի ուզում դպրոց գնալ")  # not_covered only: not in the queue

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as admin:
        await sign_up(admin, email="admin@example.com")
        await make_admin(session_maker, "admin@example.com")

        page = (await admin.get("/api/admin/review")).json()
        assert [i["id"] for i in page["items"]] == [answer_id]
        assert page["items"][0]["question"] == "My child is not breathing"
        assert page["items"][0]["flags"] == ["emergency"]

        res = await admin.post(f"/api/admin/review/{answer_id}", json={"note": "  emergency text OK  "})
        assert res.status_code == 200
        assert res.json()["reviewNote"] == "emergency text OK"

        row = await stored(session_maker, answer_id)
        assert row.reviewed_at is not None
        assert row.review_note == "emergency text OK"
        async with session_maker() as s:
            admin_id = (
                await s.execute(select(User.id).where(User.email == "admin@example.com"))
            ).scalar_one()
        assert row.reviewed_by == admin_id

        assert (await admin.get("/api/admin/review")).json()["total"] == 0
        assert (await admin.get("/api/admin/review", params={"status": "reviewed"})).json()["total"] == 1
        # not_covered answers can still be browsed with the flag filter
        covered = (await admin.get("/api/admin/review", params={"flag": "not_covered"})).json()
        assert covered["total"] == 1


async def test_mark_reviewed_without_note_and_on_wrong_ids(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    data = await ask(user_client, "My child is not breathing", "en")
    await make_admin(session_maker, "anna@example.com")

    assert (await user_client.post(f"/api/admin/review/{MISSING}", json={})).status_code == 404
    question_id = data["userMessage"]["id"]
    assert (await user_client.post(f"/api/admin/review/{question_id}", json={})).status_code == 404

    res = await user_client.post(f"/api/admin/review/{data['assistantMessage']['id']}", json={})
    assert res.status_code == 200
    assert res.json()["reviewNote"] is None and res.json()["reviewedAt"]


@pytest.mark.parametrize(
    "params",
    [{"status": "closed"}, {"flag": "unknown"}, {"page": 0}, {"page": "x"}],
)
async def test_admin_list_rejects_bad_query(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession], params: dict
) -> None:
    await make_admin(session_maker, "anna@example.com")
    assert (await user_client.get("/api/admin/review", params=params)).status_code == 422


async def test_down_rating_reopens_a_reviewed_answer(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    answer_id = (await ask(user_client, "My child is not breathing", "en"))["assistantMessage"]["id"]
    await make_admin(session_maker, "anna@example.com")  # anna is owner and admin here, to keep it short
    await user_client.post(f"/api/admin/review/{answer_id}", json={"note": "fine"})
    assert (await stored(session_maker, answer_id)).reviewed_at is not None

    await user_client.post(f"/api/messages/{answer_id}/feedback", json={"rating": "down", "comment": "wrong"})
    row = await stored(session_maker, answer_id)
    assert row.reviewed_at is None and row.needs_review is True
    assert row.review_note == "fine"  # the earlier note is kept for context
