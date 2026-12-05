import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.chat import router as chat_router
from app.main import app
from app.models import Conversation, Message
from tests.conftest import sign_up


async def send(client: AsyncClient, content: str, conversation_id: str | None = None, language: str = "hy"):
    body = {"content": content, "language": language}
    if conversation_id:
        body["conversationId"] = conversation_id
    return await client.post("/api/chat/messages", json=body)


class SpyGraph:
    """Stands in for app.ai.graph.graph: records the input, answers instantly (or fails)."""

    def __init__(self, error: Exception | None = None) -> None:
        self.inputs: list[dict] = []
        self.error = error

    async def ainvoke(self, state: dict) -> dict:
        self.inputs.append(state)
        if self.error:
            raise self.error
        return {**state, "answer": f"answer to: {state['question']}", "status": "answered", "citations": []}


async def count(session_maker: async_sessionmaker[AsyncSession], model) -> int:
    async with session_maker() as s:
        return (await s.execute(select(func.count()).select_from(model))).scalar_one()


async def test_requires_sign_in(client: AsyncClient) -> None:
    assert (await client.get("/api/conversations")).status_code == 401
    assert (await send(client, "hi")).status_code == 401


async def test_send_creates_conversation_and_saves_both_messages(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    res = await send(user_client, "  Ինչպե՞ս օգնել 2 տարեկան երեխային քնել  ")
    assert res.status_code == 200, res.text
    data = res.json()
    conv = data["conversation"]
    assert conv["title"] == "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"
    assert {"id", "title", "createdAt", "updatedAt"} == conv.keys()
    assert data["userMessage"]["role"] == "user"
    assert data["userMessage"]["content"] == "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"
    assert data["userMessage"]["conversationId"] == conv["id"]
    assistant = data["assistantMessage"]
    assert assistant["role"] == "assistant"
    assert assistant["content"].strip()  # the fake LLM's answer, through the real graph
    assert assistant["status"] == "answered"
    assert [cit["sourceTitle"] for cit in assistant["citations"]] == [
        "Փորձնական աղբյուր․ Երեկոյան քնի ծես"
    ] * 2

    assert await count(session_maker, Conversation) == 1
    assert await count(session_maker, Message) == 2


async def test_conversations_and_messages_survive_a_new_session(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    first = (await send(user_client, "first question")).json()
    conv_id = first["conversation"]["id"]
    await send(user_client, "second question", conv_id)
    await send(user_client, "another topic")

    # sign out and back in: everything is still there (it's in the database, not the browser)
    await user_client.post("/api/auth/logout")
    res = await user_client.post(
        "/api/auth/login", data={"username": "anna@example.com", "password": "correct-horse-1"}
    )
    assert res.status_code == 204

    convs = (await user_client.get("/api/conversations")).json()
    assert [c["title"] for c in convs] == ["another topic", "first question"]  # newest activity first

    msgs = (await user_client.get(f"/api/conversations/{conv_id}/messages")).json()
    assert [(m["role"], m["content"]) for m in msgs][::2] == [
        ("user", "first question"),
        ("user", "second question"),
    ]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]


async def test_sending_to_old_conversation_moves_it_to_top(user_client: AsyncClient) -> None:
    old = (await send(user_client, "old")).json()["conversation"]["id"]
    await send(user_client, "new")
    await send(user_client, "old again", old)
    convs = (await user_client.get("/api/conversations")).json()
    assert convs[0]["id"] == old


async def test_graph_gets_language_and_last_10_messages_without_the_new_question(
    user_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    spy = SpyGraph()
    monkeypatch.setattr(chat_router, "graph", spy)

    conv_id = (await send(user_client, "q0")).json()["conversation"]["id"]
    for i in range(1, 7):
        await send(user_client, f"q{i}", conv_id)  # 7 questions + 7 answers saved
    await send(user_client, "new question", conv_id, language="en")

    state = spy.inputs[-1]
    assert state["question"] == "new question"
    assert state["language"] == "en"
    history = state["history"]
    assert len(history) == 10
    assert all(h["content"] != "new question" for h in history)
    # the LAST 10, oldest first: q2, answer, q3, answer, ... q6, answer
    assert history[0] == {"role": "user", "content": "q2"}
    assert history[-1] == {"role": "assistant", "content": "answer to: q6"}
    assert spy.inputs[0]["history"] == []


async def test_graph_failure_saves_nothing_so_user_can_retry(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    conv_id = (await send(user_client, "works")).json()["conversation"]["id"]
    monkeypatch.setattr(chat_router, "graph", SpyGraph(error=RuntimeError("model down")))

    res = await send(user_client, "fails in old conversation", conv_id)
    assert res.status_code == 503
    assert res.json()["detail"] == "llm_unavailable"
    res = await send(user_client, "fails in new conversation")
    assert res.status_code == 503

    assert await count(session_maker, Conversation) == 1  # the new one was removed again
    assert await count(session_maker, Message) == 2  # only "works" + its answer


async def test_bedrock_access_denied_is_llm_unavailable(user_client: AsyncClient, monkeypatch) -> None:
    class AccessDeniedException(Exception):
        pass

    monkeypatch.setattr(chat_router, "graph", SpyGraph(error=AccessDeniedException("no model access")))
    res = await send(user_client, "hi")
    assert res.status_code == 503
    assert res.json()["detail"] == "llm_unavailable"


async def test_timeout(user_client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chat_router, "graph", SpyGraph(error=TimeoutError()))
    res = await send(user_client, "slow")
    assert res.status_code == 504
    assert res.json()["detail"] == "llm_timeout"


@pytest.mark.parametrize("content", ["", "   ", "ա" * 2001])
async def test_invalid_content_rejected(user_client: AsyncClient, content: str) -> None:
    assert (await send(user_client, content)).status_code == 422


async def test_other_users_cannot_see_or_use_my_conversation(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    conv_id = (await send(user_client, "private")).json()["conversation"]["id"]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await sign_up(other, email="mallory@example.com")
        assert (await other.get("/api/conversations")).json() == []
        assert (await other.get(f"/api/conversations/{conv_id}/messages")).status_code == 404
        assert (await send(other, "sneaky", conv_id)).status_code == 404
        assert (await other.delete(f"/api/conversations/{conv_id}")).status_code == 404

    assert await count(session_maker, Message) == 2


async def test_delete_conversation_removes_its_messages(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    conv_id = (await send(user_client, "to delete")).json()["conversation"]["id"]
    keep = (await send(user_client, "to keep")).json()["conversation"]["id"]

    assert (await user_client.delete(f"/api/conversations/{conv_id}")).status_code == 204
    assert [c["id"] for c in (await user_client.get("/api/conversations")).json()] == [keep]
    assert (await user_client.get(f"/api/conversations/{conv_id}/messages")).status_code == 404
    assert await count(session_maker, Message) == 2


async def test_unknown_conversation_is_404(user_client: AsyncClient) -> None:
    missing = "00000000-0000-0000-0000-000000000000"
    assert (await user_client.get(f"/api/conversations/{missing}/messages")).status_code == 404
    assert (await send(user_client, "hi", missing)).status_code == 404
