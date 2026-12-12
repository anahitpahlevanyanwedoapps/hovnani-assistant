"""Trace of one graph run, collected through LangChain callbacks (the graph itself knows nothing about it).

Pass a `GraphTracer` in the run config: `graph.ainvoke(state, config={"callbacks": [tracer]})`. LangGraph then
reports every node start / end and every chat-model call made inside a node (the callbacks follow the run into
the nodes). From those the tracer builds a flat list of spans:

- kind "node": one per graph node that ran (guardrails, route, analyze, retrieve, rerank, answer, ...), with
  its timing, status, the review flags it added, and a SAFE summary of what it decided (`summarize_node`).
  AWS calls that are not chat models (Knowledge Base Retrieve, ApplyGuardrail, Cohere Rerank) are timed as
  part of their node.
- kind "llm": one per chat-model call, under its node: model id, input / output tokens, stop reason, cost.

Privacy: no span ever holds the question, the history, an answer, a passage text or anything the model wrote
from them (e.g. the analysis' search query or topic). Only ids, titles of our own sources, numbers, enum
values and flags. Error spans keep the exception TYPE only (messages can contain request data).
"""

import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from langchain_core.callbacks import AsyncCallbackHandler

from app.observability.cost import estimate_cost

MAX_PASSAGES_IN_SPAN = 20


class GraphTracer(AsyncCallbackHandler):
    """Collects spans of ONE graph run. Not thread-safe; create one per request."""

    def __init__(self) -> None:
        self.started_at = datetime.now(UTC)
        self._t0 = time.perf_counter()
        self.spans: list[dict] = []
        self._by_run: dict[UUID, dict] = {}  # open node / llm spans by LangChain run id
        self._root: UUID | None = None

    # --- helpers ---

    def _now_ms(self) -> float:
        return round((time.perf_counter() - self._t0) * 1000, 1)

    def _open(self, run_id: UUID, span: dict) -> dict:
        span.update(
            id=len(self.spans) + 1, start_ms=self._now_ms(), duration_ms=None, status="running", error=None
        )
        self.spans.append(span)
        self._by_run[run_id] = span
        return span

    def _close(self, run_id: UUID, status: str, error: BaseException | None = None) -> dict | None:
        span = self._by_run.pop(run_id, None)
        if span is None:
            return None
        span["duration_ms"] = round(self._now_ms() - span["start_ms"], 1)
        span["status"] = status
        if error is not None:
            span["error"] = type(error).__name__
        return span

    def _open_node_span(self, node: str | None) -> dict | None:
        """The running span of graph node `node` (the latest one, if the node ran twice)."""
        for span in reversed(self.spans):
            if span["kind"] == "node" and span["name"] == node and span["status"] == "running":
                return span
        return None

    # --- chains: the graph itself and its nodes ---

    async def on_chain_start(
        self,
        serialized: dict[str, Any] | None,
        inputs: Any,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        if parent_run_id is None:
            self._root = run_id
            return
        name = kwargs.get("name")
        node = (metadata or {}).get("langgraph_node")
        # a node run: named like its node and tagged with its graph step; branch functions such as
        # `_after_route` run inside the node with other tags and are skipped
        if name and name == node and any(t.startswith("graph:step:") for t in tags or []):
            self._open(run_id, {"kind": "node", "name": name, "parent": None, "flags": [], "details": {}})

    async def on_chain_end(self, outputs: Any, *, run_id: UUID, **kwargs: Any) -> None:
        span = self._close(run_id, "ok")
        if span is not None and isinstance(outputs, dict):
            span["flags"] = list(outputs.get("review_flags") or [])
            span["details"] = summarize_node(outputs)

    async def on_chain_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._close(run_id, "error", error)

    # --- chat-model calls inside nodes ---

    async def on_chat_model_start(
        self,
        serialized: dict[str, Any] | None,
        messages: Any,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        meta = metadata or {}
        node = meta.get("langgraph_node")
        parent = self._open_node_span(node)
        self._open(
            run_id,
            {
                "kind": "llm",
                "name": f"{node or 'model'}.llm",
                "parent": parent["id"] if parent else None,
                "node": node,
                "model": meta.get("ls_model_name") or meta.get("ls_provider"),
                "input_tokens": None,
                "output_tokens": None,
                "cost_usd": None,
                "stop_reason": None,
            },
        )

    async def on_llm_end(self, response: Any, *, run_id: UUID, **kwargs: Any) -> None:
        span = self._close(run_id, "ok")
        if span is None:
            return
        message = _first_message(response)
        usage = getattr(message, "usage_metadata", None) or {}
        meta = getattr(message, "response_metadata", None) or {}
        span["input_tokens"] = usage.get("input_tokens")
        span["output_tokens"] = usage.get("output_tokens")
        span["stop_reason"] = meta.get("stopReason") or meta.get("stop_reason")
        span["model"] = span["model"] or meta.get("model_id") or meta.get("model_name")
        span["cost_usd"] = estimate_cost(span["model"], span["input_tokens"], span["output_tokens"])

    async def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._close(run_id, "error", error)

    # --- result ---

    def finish(self) -> dict:
        """Close what is still open (a timeout or cancellation stopped it) and add up the totals."""
        for run_id in list(self._by_run):
            self._close(run_id, "cancelled")
        llm = [s for s in self.spans if s["kind"] == "llm"]
        costs = [s["cost_usd"] for s in llm]
        return {
            "started_at": self.started_at,
            "duration_ms": int(self._now_ms()),
            "path": [s["name"] for s in self.spans if s["kind"] == "node"],
            "models": sorted({s["model"] for s in llm if s["model"]}),
            "llm_calls": len(llm),
            "input_tokens": _sum([s["input_tokens"] for s in llm]),
            "output_tokens": _sum([s["output_tokens"] for s in llm]),
            "cost_usd": round(sum(c for c in costs if c is not None), 6)
            if any(c is not None for c in costs)
            else (0.0 if not llm else None),
            "cost_complete": all(c is not None for c in costs),
            "spans": self.spans,
        }


def _sum(values: list[int | None]) -> int | None:
    known = [v for v in values if v is not None]
    return sum(known) if known else None


def _first_message(response: Any) -> Any:
    try:
        return response.generations[0][0].message
    except (AttributeError, IndexError):
        return None


def _passage(p: dict) -> dict:
    out = {
        "id": p.get("id"),
        "title": p.get("source_title"),
        "page": p.get("page"),
        "score": _round(p.get("score")),
    }
    if p.get("rerank_score") is not None:
        out["rerank_score"] = _round(p["rerank_score"])
    return out


def _round(value: Any) -> float | None:
    return round(float(value), 3) if isinstance(value, int | float) else None


def summarize_node(update: dict) -> dict:
    """What a node decided, from the state keys it returned. WHITELIST: only safe fields are copied."""
    d: dict[str, Any] = {}
    if guard := update.get("guard"):
        d["guard"] = {k: guard.get(k) for k in ("decision", "reason", "filters")}
    if route := update.get("route"):
        d["route"] = {
            "intent": route.get("intent"),
            "collection": route.get("collection"),
            "confidence": _round(route.get("confidence")),
            "medical": route.get("medical"),
        }
    if "collection" in update:
        d["collection"] = update["collection"]
    if (analysis := update.get("analysis")) is not None:
        d["analysis"] = {
            "urgency": analysis.get("urgency"),
            "age_group": analysis.get("age_group"),
            "has_child_age": analysis.get("child_age") is not None,
            "grade": analysis.get("grade"),
            "age_dependent": analysis.get("age_dependent"),
            "age_remembered": bool(analysis.get("age_remembered")),
            "missing_info": len(analysis.get("missing_info") or []),
        }
    if retrieval_filter := update.get("retrieval_filter"):
        d["retrieval_filter"] = {k: retrieval_filter.get(k) for k in ("age_group", "relaxed")}
    if "passages" in update:
        passages = update.get("passages") or []
        d["passages"] = {
            "count": len(passages),
            "items": [_passage(p) for p in passages[:MAX_PASSAGES_IN_SPAN]],
        }
    if rerank := update.get("rerank"):
        d["rerank"] = {
            k: rerank.get(k)
            for k in (
                "provider",
                "used",
                "candidates",
                "kept",
                "dropped",
                "error",
                "latency_ms",
                "before",
                "after",
            )
            if k in rerank
        }
    if "citations" in update:
        d["cited_ids"] = [c.get("id") for c in update.get("citations") or []]
    if "answer" in update:
        d["answer_chars"] = len(update.get("answer") or "")
    if context := update.get("context"):
        d["context"] = context  # numbers only (answer node)
    for key in ("status", "confidence", "asked_fact"):
        if update.get(key) is not None:
            d[key] = update[key]
    if referral := update.get("referral"):
        d["referral"] = {"kind": referral.get("kind"), "urgent": referral.get("urgent")}
    if update.get("forget_memory"):
        d["forget_memory"] = True
    return d
