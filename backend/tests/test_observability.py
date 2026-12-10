"""Request ids, log redaction, cost estimates, traces of chat requests and the admin trace endpoints."""

import json
import logging
import uuid

import pytest
from httpx import AsyncClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Conversation, Trace
from app.observability.cost import estimate_cost, price_for
from app.observability.logs import JsonFormatter, RequestIdFilter, redact
from tests.conftest import count_rows, make_admin, send_message

QUESTION = "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել"
MODEL_ID = "us.anthropic.claude-haiku-4-5-20251001-v1:0"


async def traces(session_maker: async_sessionmaker[AsyncSession]) -> list[Trace]:
    async with session_maker() as s:
        return list(await s.scalars(select(Trace).order_by(Trace.created_at)))


# ---------- request id ----------


async def test_every_response_has_a_request_id(client: AsyncClient) -> None:
    res = await client.get("/api/health")
    assert len(res.headers["x-request-id"]) == 32


async def test_a_safe_client_request_id_is_kept_and_an_unsafe_one_replaced(client: AsyncClient) -> None:
    res = await client.get("/api/health", headers={"X-Request-ID": "frontend-1234abcd"})
    assert res.headers["x-request-id"] == "frontend-1234abcd"
    res = await client.get("/api/health", headers={"X-Request-ID": "hello <script> world"})
    assert res.headers["x-request-id"] != "hello <script> world"
    assert len(res.headers["x-request-id"]) == 32


# ---------- logs ----------


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("key AKIAABCDEFGHIJKLMNOP used", "AKIAABCDEFGHIJKLMNOP"),
        ("Authorization: Bearer abc.def.ghijklmnop", "abc.def.ghijklmnop"),
        ("cookie session=s3cr3t-value; path=/", "s3cr3t-value"),
        ('{"secret_key": "very-secret-123"}', "very-secret-123"),
        ("password=hunter2hunter2", "hunter2hunter2"),
    ],
)
def test_redact_masks_secrets(text: str, secret: str) -> None:
    assert secret not in redact(text)


def test_json_log_line_has_request_id_and_is_redacted() -> None:
    record = logging.LogRecord("app.x", logging.INFO, __file__, 1, "token=abcdef123456 done", None, None)
    RequestIdFilter().filter(record)
    line = json.loads(JsonFormatter().format(record))
    assert line["request_id"] == "-"
    assert line["level"] == "INFO"
    assert "abcdef123456" not in line["message"]


# ---------- cost ----------


def test_price_by_longest_matching_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.settings import get_settings

    monkeypatch.setattr(
        get_settings(), "llm_prices", {"claude-haiku": (9.0, 9.0), "claude-haiku-4-5": (1.0, 5.0)}
    )
    assert price_for(MODEL_ID) == (1.0, 5.0)
    assert estimate_cost(MODEL_ID, 1_000_000, 200_000) == pytest.approx(2.0)
    assert price_for("some-other-model") is None
    assert estimate_cost("some-other-model", 10, 10) is None
    assert estimate_cost(MODEL_ID, None, 10) is None


# ---------- traces of chat requests ----------


class _FakeBedrock(GenericFakeChatModel):
    """The fake model, reporting a Bedrock model id and token usage like ChatBedrockConverse does."""

    def _get_ls_params(self, stop=None, **kwargs):
        return {**super()._get_ls_params(stop=stop, **kwargs), "ls_model_name": MODEL_ID}


async def test_answer_saves_a_trace_with_spans_tokens_and_cost(
    user_client: AsyncClient,
    session_maker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.chat.ai.nodes import answer as answer_node

    reply = AIMessage(
        content="Պահպանեք նույն ծեսը [1]։",
        usage_metadata={"input_tokens": 1200, "output_tokens": 80, "total_tokens": 1280},
        response_metadata={"stopReason": "end_turn"},
    )
    monkeypatch.setattr(answer_node, "get_llm", lambda: _FakeBedrock(messages=iter([reply])))

    res = await send_message(user_client, QUESTION)
    assert res.status_code == 200, res.text
    body = res.json()

    [trace] = await traces(session_maker)
    assert trace.request_id == res.headers["x-request-id"]
    assert str(trace.message_id) == body["assistantMessage"]["id"]
    assert str(trace.conversation_id) == body["conversation"]["id"]
    assert trace.outcome == "ok"
    assert trace.status == "answered"
    assert trace.path == ["guardrails", "route", "analyze", "retrieve", "rerank", "answer", "output_check"]
    assert trace.prompt_versions["answer"].startswith("v")
    assert trace.models == [MODEL_ID]
    assert (trace.llm_calls, trace.input_tokens, trace.output_tokens) == (1, 1200, 80)
    assert trace.cost_usd == pytest.approx((1200 * 1.0 + 80 * 5.0) / 1_000_000)
    assert trace.cost_complete is True

    spans = {s["name"]: s for s in trace.spans}
    assert spans["retrieve"]["details"]["passages"]["count"] > 0
    assert spans["answer"]["details"]["context"]["budget"] == 12000
    assert spans["answer"]["details"]["context"]["used_tokens"] > 0
    llm = spans["answer.llm"]
    assert llm["parent"] == spans["answer"]["id"]
    assert llm["stop_reason"] == "end_turn"
    assert all(s["status"] == "ok" and s["duration_ms"] is not None for s in trace.spans)

    # no user text and no answer text anywhere in the trace
    stored = json.dumps(trace.spans, ensure_ascii=False)
    assert QUESTION not in stored
    assert "երեխային" not in stored
    assert "ծեսը" not in stored


async def test_fake_model_without_usage_has_unknown_cost(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    assert (await send_message(user_client, QUESTION)).status_code == 200
    [trace] = await traces(session_maker)
    assert trace.llm_calls == 1
    assert trace.input_tokens is None
    assert trace.cost_usd is None
    assert trace.cost_complete is False


async def test_paths_without_a_model_call_cost_nothing(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    res = await send_message(user_client, "My child is not breathing", language="en")
    assert res.status_code == 200
    [trace] = await traces(session_maker)
    assert trace.path == ["guardrails", "emergency"]
    assert trace.review_flags == ["emergency"]
    assert (trace.llm_calls, trace.cost_usd, trace.cost_complete) == (0, 0.0, True)


async def test_a_failed_answer_saves_an_error_trace(
    user_client: AsyncClient,
    session_maker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.chat import router as chat_router

    class Broken:
        async def ainvoke(self, *args, **kwargs):
            raise RuntimeError("model down")

    monkeypatch.setattr(chat_router, "graph", Broken())
    res = await send_message(user_client, QUESTION)
    assert res.status_code == 503
    assert await count_rows(session_maker, Conversation) == 0  # the new conversation was removed again
    [trace] = await traces(session_maker)
    assert (trace.outcome, trace.error_code) == ("error", "llm_unavailable")
    assert trace.conversation_id is None
    assert trace.message_id is None
    assert trace.request_id == res.headers["x-request-id"]


# ---------- admin API ----------


async def test_traces_are_for_admins_only(client: AsyncClient, user_client: AsyncClient) -> None:
    res = await user_client.get("/api/admin/traces")
    assert res.status_code == 403
    await user_client.post("/api/auth/logout")
    assert (await client.get("/api/admin/traces")).status_code == 401


async def test_admin_lists_filters_and_opens_traces(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    await make_admin(session_maker, "anna@example.com")
    first = await send_message(user_client, QUESTION)
    await send_message(user_client, "My child is not breathing", language="en")

    res = await user_client.get("/api/admin/traces")
    assert res.status_code == 200
    page = res.json()
    assert page["total"] == 2
    assert page["pageSize"] == 50
    newest = page["items"][0]
    assert newest["path"] == ["guardrails", "emergency"]
    assert "spans" not in newest

    by_flag = (await user_client.get("/api/admin/traces", params={"flag": "emergency"})).json()
    assert by_flag["total"] == 1
    request_id = first.headers["x-request-id"]
    by_id = (await user_client.get("/api/admin/traces", params={"requestId": request_id})).json()
    assert [t["requestId"] for t in by_id["items"]] == [request_id]
    message_id = first.json()["assistantMessage"]["id"]
    by_message = (await user_client.get("/api/admin/traces", params={"messageId": message_id})).json()
    assert by_message["total"] == 1
    assert (await user_client.get("/api/admin/traces", params={"outcome": "problem"})).json()["total"] == 0
    assert (await user_client.get("/api/admin/traces", params={"minMs": 10_000_000})).json()["total"] == 0
    assert (await user_client.get("/api/admin/traces", params={"flag": "bogus"})).status_code == 422

    detail = (await user_client.get(f"/api/admin/traces/{by_id['items'][0]['id']}")).json()
    assert detail["promptVersions"]["answer"].startswith("v")
    assert [s["name"] for s in detail["spans"] if s["kind"] == "node"] == detail["path"]
    assert (await user_client.get(f"/api/admin/traces/{uuid.uuid4()}")).status_code == 404


async def test_review_items_link_to_their_trace(
    user_client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    await make_admin(session_maker, "anna@example.com")
    res = await send_message(user_client, "My child is not breathing", language="en")
    [item] = (await user_client.get("/api/admin/review")).json()["items"]
    [trace] = await traces(session_maker)
    assert item["id"] == res.json()["assistantMessage"]["id"]
    assert item["traceId"] == str(trace.id)
