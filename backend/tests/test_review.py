"""Review flags, user feedback and the admin review queue."""

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.chat import router as chat_router
from app.chat.ai.graph import graph
from app.chat.ai.state import needs_review
from app.main import app
from app.models import Message, User
from tests.conftest import sign_up


class FlaggingGraph:
    """Stands in for the graph: answers instantly with the given review flags."""

    def __init__(self, flags: list[str], collection: str | None = "parenting") -> None:
        self.flags = flags
        self.collection = collection

    async def ainvoke(self, state: dict, config: dict | None = None) -> dict:
        return {
            **state,
            "answer": "an answer",
            "status": "answered",
            "citations": [],
            "collection": self.collection,
            "review_flags": self.flags,
        }


async def send(client: AsyncClient, content: str = "question") -> dict:
    res = await client.post("/api/chat/messages", json={"content": content, "language": "hy"})
    assert res.status_code == 200, res.text
    return res.json()


async def make_admin(session_maker: async_sessionmaker[AsyncSession], email: str) -> None:
    async with session_maker() as s:
        await s.execute(update(User).where(User.email == email).values(is_superuser=True))
        await s.commit()


async def stored(session_maker: async_sessionmaker[AsyncSession], message_id: str) -> Message:
    async with session_maker() as s:
        return (await s.execute(select(Message).where(Message.id == uuid.UUID(message_id)))).scalar_one()


# ---------- graph ----------


async def test_normal_answer_has_no_flags() -> None:
    final = await graph.ainvoke({"question": "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել", "language": "hy"})
    assert final["review_flags"] == []


async def test_not_covered_and_emergency_are_flagged() -> None:
    # fake KB has nothing for "school"
    final = await graph.ainvoke({"question": "Երեխաս չի ուզում դպրոց գնալ", "language": "hy"})
    assert final["status"] == "refused"
    assert final["review_flags"] == ["not_covered"]
    assert not needs_review(final["review_flags"])

    final = await graph.ainvoke({"question": "My child is not breathing", "language": "en"})
    assert final["review_flags"] == ["emergency"]
    assert needs_review(final["review_flags"])


# ---------- saving ----------


@pytest.mark.parametrize(
    ("flags", "expected"),
    [([], False), (["not_covered"], False), (["retrieval_weak", "retrieval_weak"], True)],
)
async def test_flags_are_saved_with_the_answer(
    user_client: AsyncClient,
    session_maker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    flags: list[str],
    expected: bool,
) -> None:
    monkeypatch.setattr(chat_router, "graph", FlaggingGraph(flags))
    data = await send(user_client)
    assistant = data["assistantMessage"]
    assert "reviewFlags" not in assistant and "needsReview" not in assistant  # never shown to users
    assert assistant["feedback"] is None

    row = await stored(session_maker, assistant["id"])
    assert row.review_flags == list(dict.fromkeys(flags))
    assert row.needs_review is expected
    assert row.collection == "parenting"


# ---------- feedback ----------


async def test_feedback_up_then_down_then_up(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    data = await send(user_client, "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել")
    answer_id = data["assistantMessage"]["id"]
    conv_id = data["conversation"]["id"]

    res = await user_client.post(f"/api/messages/{answer_id}/feedback", json={"rating": "up"})
    assert res.status_code == 200, res.text
    assert res.json()["rating"] == "up"
    msgs = (await user_client.get(f"/api/conversations/{conv_id}/messages")).json()
    assert [m.get("feedback") for m in msgs] == [None, "up"]
    assert (await stored(session_maker, answer_id)).needs_review is False

    res = await user_client.post(
        f"/api/messages/{answer_id}/feedback", json={"rating": "down", "comment": "  too vague  "}
    )
    assert res.json()["comment"] == "too vague"
    assert (await stored(session_maker, answer_id)).needs_review is True

    await user_client.post(f"/api/messages/{answer_id}/feedback", json={"rating": "up"})
    assert (await stored(session_maker, answer_id)).needs_review is False  # no flag keeps it


# ---------- admin ----------


async def test_admin_review_flow(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    await sign_up(client)  # anna: a normal user
    monkeypatch.setattr(chat_router, "graph", FlaggingGraph(["retrieval_weak"]))
    flagged = (await send(client, "weak question"))["assistantMessage"]["id"]
    monkeypatch.setattr(chat_router, "graph", FlaggingGraph([]))
    rated = (await send(client, "rated question"))["assistantMessage"]["id"]
    await client.post(f"/api/messages/{rated}/feedback", json={"rating": "down", "comment": "wrong"})
    await send(client, "fine question")  # not in the queue

    assert (await client.get("/api/admin/review")).status_code == 403

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as admin:
        await sign_up(admin, email="admin@example.com")
        await make_admin(session_maker, "admin@example.com")

        page = (await admin.get("/api/admin/review")).json()
        assert page["total"] == 2
        assert [i["id"] for i in page["items"]] == [rated, flagged]  # newest first
        item = page["items"][0]
        assert item["question"] == "rated question"
        assert item["answer"] == "an answer"
        assert item["feedback"]["rating"] == "down" and item["feedback"]["comment"] == "wrong"
        assert "email" not in item and item["userId"]
        assert page["items"][1]["flags"] == ["retrieval_weak"]

        only_weak = (await admin.get("/api/admin/review", params={"flag": "retrieval_weak"})).json()
        assert [i["id"] for i in only_weak["items"]] == [flagged]
        only_down = (await admin.get("/api/admin/review", params={"flag": "feedback_down"})).json()
        assert [i["id"] for i in only_down["items"]] == [rated]
        assert (await admin.get("/api/admin/review", params={"flag": "nope"})).status_code == 422

        res = await admin.post(f"/api/admin/review/{flagged}", json={"note": "KB needs a better source"})
        assert res.status_code == 200, res.text
        assert res.json()["reviewNote"] == "KB needs a better source"
        assert res.json()["reviewedAt"]

        open_ids = [i["id"] for i in (await admin.get("/api/admin/review")).json()["items"]]
        assert open_ids == [rated]
        reviewed = (await admin.get("/api/admin/review", params={"status": "reviewed"})).json()
        assert [i["id"] for i in reviewed["items"]] == [flagged]
