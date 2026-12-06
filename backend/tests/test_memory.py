"""The child's age remembered across conversations (app/memory). Fake providers only, never calls AWS."""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update

from app.chat.ai.facts import QUESTIONS, apply_saved_facts, memory_facts
from app.chat.ai.nodes.answer import situation_block
from app.main import app
from app.memory.store import current_facts
from app.models import UserMemory
from tests.conftest import count_rows, send_message, sign_up

SLEEP_HY = "Ինչպե՞ս օգնել երեխային քնել"
EATING_HY = "Երեխաս քմահաճ է ուտելիս, ի՞նչ անեմ"


async def _answer_age(client: AsyncClient, reply: str) -> None:
    """Ask an age-dependent question, then answer the age question with `reply`."""
    res = await send_message(client, SLEEP_HY)
    assert res.json()["assistantMessage"]["askedFact"] == "child_age"
    res = await send_message(client, reply, res.json()["conversation"]["id"])
    assert res.status_code == 200, res.text


async def _set_saved_at(session_maker, when: datetime) -> None:
    async with session_maker() as s:
        await s.execute(update(UserMemory).values(updated_at=when))
        await s.commit()


# ---------- pure functions ----------


def test_memory_facts_only_from_an_age_answer() -> None:
    assert memory_facts({"fact": "child_age", "fields": {"child_age": 4.0}}) == {"child_age": 4.0}
    assert memory_facts({"fact": "child_age", "fields": {"age_group": "preschool"}}) == {
        "age_group": "preschool",
        "age_range": "3–6",
    }
    assert memory_facts({"fact": "grade", "fields": {"grade": 5}}) is None
    assert memory_facts(None) is None


def test_current_facts_grows_an_exact_age_and_expires_a_range() -> None:
    now = datetime(2026, 12, 5, tzinfo=UTC)
    year_ago = now - timedelta(days=366)
    assert current_facts(UserMemory(child_age=4.0, updated_at=year_ago), now) == {"child_age": 5.0}
    assert current_facts(UserMemory(child_age=17.5, updated_at=year_ago), now) is None  # over 18
    fresh_range = UserMemory(age_group="preschool", age_range="3–6", updated_at=now - timedelta(days=30))
    assert current_facts(fresh_range, now) == {"age_group": "preschool", "age_range": "3–6"}
    old_range = UserMemory(age_group="preschool", age_range="3–6", updated_at=year_ago)
    assert current_facts(old_range, now) is None
    assert current_facts(None, now) is None


def test_age_from_this_conversation_wins_over_memory() -> None:
    analysis = {"child_age": 8.0, "age_group": "school", "context": [], "missing_info": []}
    assert apply_saved_facts(analysis, {"child_age": 4.0}) == analysis


def test_saved_age_fills_a_missing_age() -> None:
    analysis = {"child_age": None, "age_group": None, "context": [], "missing_info": ["child_age"]}
    out = apply_saved_facts(analysis, {"child_age": 4.2})
    assert out["child_age"] == 4.2 and out["age_group"] == "preschool" and out["age_remembered"]
    assert out["missing_info"] == []
    out = apply_saved_facts(analysis, {"age_group": "toddler", "age_range": "1–3"}, "en")
    assert out["age_group"] == "toddler" and out["context"] == ["1–3 years"]
    assert "remembered from an earlier conversation" in situation_block(out)


# ---------- through the API ----------


async def test_no_memory_by_default(user_client: AsyncClient) -> None:
    res = await user_client.get("/api/users/me/memory")
    assert res.status_code == 200
    assert res.json() == {"childAge": None, "ageGroup": None, "ageRange": None, "savedAt": None}


async def test_memory_needs_sign_in(client: AsyncClient) -> None:
    assert (await client.get("/api/users/me/memory")).status_code == 401
    assert (await client.delete("/api/users/me/memory")).status_code == 401


async def test_typed_age_is_remembered_and_not_asked_again(user_client: AsyncClient) -> None:
    await _answer_age(user_client, "4 տարեկան")
    memory = (await user_client.get("/api/users/me/memory")).json()
    assert memory["childAge"] == 4.0 and memory["ageRange"] is None and memory["savedAt"]

    # a NEW conversation: the age-dependent question is answered right away
    res = await send_message(user_client, EATING_HY)
    assistant = res.json()["assistantMessage"]
    assert assistant["askedFact"] is None
    assert assistant["content"] != QUESTIONS["child_age"]["hy"]
    assert assistant["analysis"]["child_age"] == 4.0
    assert assistant["analysis"]["age_remembered"] is True


async def test_range_chip_is_remembered(user_client: AsyncClient) -> None:
    await _answer_age(user_client, "3–6")
    memory = (await user_client.get("/api/users/me/memory")).json()
    assert memory["childAge"] is None
    assert memory["ageGroup"] == "preschool" and memory["ageRange"] == "3–6"


async def test_age_in_the_question_is_used_and_not_saved(user_client: AsyncClient) -> None:
    await _answer_age(user_client, "4")
    res = await send_message(user_client, "Ինչպե՞ս օգնել 8 տարեկան երեխային քնել")
    analysis = res.json()["assistantMessage"]["analysis"]
    assert analysis["child_age"] == 8.0 and not analysis.get("age_remembered")
    assert (await user_client.get("/api/users/me/memory")).json()["childAge"] == 4.0


async def test_new_answer_replaces_the_saved_age(user_client: AsyncClient, session_maker) -> None:
    await _answer_age(user_client, "4")
    await user_client.delete("/api/users/me/memory")
    await _answer_age(user_client, "1–3")
    memory = (await user_client.get("/api/users/me/memory")).json()
    assert memory["childAge"] is None and memory["ageRange"] == "1–3"
    assert await count_rows(session_maker, UserMemory) == 1


async def test_expired_range_asks_again(user_client: AsyncClient, session_maker) -> None:
    await _answer_age(user_client, "3–6")
    await _set_saved_at(session_maker, datetime.now(UTC) - timedelta(days=400))
    assert (await user_client.get("/api/users/me/memory")).json()["ageRange"] is None
    res = await send_message(user_client, EATING_HY)
    assert res.json()["assistantMessage"]["askedFact"] == "child_age"


async def test_clear_memory(user_client: AsyncClient, session_maker) -> None:
    await _answer_age(user_client, "4")
    res = await user_client.delete("/api/users/me/memory")
    assert res.status_code == 204
    assert (await user_client.get("/api/users/me/memory")).json()["childAge"] is None
    assert await count_rows(session_maker, UserMemory) == 0
    res = await send_message(user_client, EATING_HY)
    assert res.json()["assistantMessage"]["askedFact"] == "child_age"
    # clearing twice is fine
    assert (await user_client.delete("/api/users/me/memory")).status_code == 204


@pytest.mark.usefixtures("session_maker")
async def test_memory_is_per_user(user_client: AsyncClient) -> None:
    await _answer_age(user_client, "4")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await sign_up(other, email="bob@example.com")
        assert (await other.get("/api/users/me/memory")).json()["childAge"] is None
        res = await send_message(other, EATING_HY)
        assert res.json()["assistantMessage"]["askedFact"] == "child_age"
        await other.delete("/api/users/me/memory")  # Bob clearing his memory leaves Anna's alone
    assert (await user_client.get("/api/users/me/memory")).json()["childAge"] == 4.0


# ---------- forgetting from the chat ("forget_memory" intent) ----------

FORGET_TEXTS = [
    "Մոռացիր երեխայիս տարիքը",
    "խնդրում եմ մաքրիր հիշողությունը, մի հիշիր երեխայի տարիքը",
    "Forget child's age",
    "Please clear your memory",
]


@pytest.mark.parametrize("text", FORGET_TEXTS)
def test_fake_router_detects_forget_requests(text: str) -> None:
    from app.chat.ai.nodes.route import _fake_route

    assert _fake_route(text).intent == "forget_memory"


@pytest.mark.parametrize("text", ["Երեխաս ամեն ինչ մոռանում է, ի՞նչ անեմ", "My son forgets his homework"])
def test_child_forgetting_is_still_a_question(text: str) -> None:
    from app.chat.ai.nodes.route import _fake_route

    assert _fake_route(text).intent == "question"


async def test_forget_node_answers_without_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.chat.ai.nodes.forget_memory import TEXTS
    from tests.conftest import forbid_answer_model, run_graph

    forbid_answer_model(monkeypatch)
    visited, final = await run_graph({"question": "Forget my child's age", "language": "en"})
    assert visited == ["guardrails", "route", "forget_memory"]
    assert final["forget_memory"] is True
    assert final["answer"] == TEXTS["en"] and final["status"] == "answered"


async def test_forget_from_chat_clears_memory(user_client: AsyncClient, session_maker) -> None:
    await _answer_age(user_client, "4")
    res = await send_message(user_client, "Մոռացիր երեխայիս տարիքը")
    assert res.status_code == 200
    assert res.json()["assistantMessage"]["status"] == "answered"
    assert await count_rows(session_maker, UserMemory) == 0
    res = await send_message(user_client, EATING_HY)
    assert res.json()["assistantMessage"]["askedFact"] == "child_age"
