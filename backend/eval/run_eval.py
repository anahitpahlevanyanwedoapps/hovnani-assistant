"""Run the evaluation cases (eval/cases.yaml) through the Assistant graph and score them.

    cd backend
    uv run python eval/run_eval.py                       # all cases
    uv run python eval/run_eval.py --only greeting_hy,fever_38
    uv run python eval/run_eval.py --repeat 3            # each case 3 times (models are not deterministic)
    uv run python eval/run_eval.py --retries 3 --backoff 10   # more patience with Bedrock throttling
    uv run python eval/run_eval.py --rerank both --delay 5 --retries 3 --backoff 10   # reranking off vs on

--rerank off|on|both overrides RERANK_PROVIDER for this run: off = none; on = --rerank-provider (default:
RERANK_PROVIDER from .env when it is bedrock / llm, else llm); fake when KNOWLEDGE_PROVIDER=fake, so a fake
setup never calls AWS. "both" runs every case twice, off then on, with
otherwise identical settings, and writes ONE comparison report: eval/results/<date>_<sha>_rerank-compare.md
(+ .json). Per case it also records retrieval metrics: rank of the expected source in the passages sent to
the answer model (hit@1, hit@RERANK_TOP_N, reciprocal rank -> MRR), context size (passages / characters
sent to the answer model), rerank latency / error / dropped-all.

Document-update cases (`setup:` in cases.yaml): before the question, the listed documents are sent through
the real ingestion service and worker (create / replace / patch / delete, in order) into an in-memory
database and a LOCAL Knowledge Base (FakeKnowledgeWriter: the chunk files the pipeline uploaded, searched by
word overlap instead of vectors); the graph's search reads that instead of Bedrock for this case. The models
stay as configured. The real Knowledge Base is never written. Check `knowledge_clean`: every chunk row is
searchable exactly once and nothing obsolete is left (no duplicates).

Throttling: a case is THROTTLED when Bedrock answered ThrottlingException, either as an error or inside a node
that then fell back (router / emergency check / guardrail log a warning). Such a case is retried up to
--retries times with exponential backoff; if it is still throttled it is reported separately and left out of
the pass rate and the metrics, so throttling never shows up as a failed case.

Uses the providers CONFIGURED in backend/.env (real Bedrock when it says so; this costs money and needs
AWS credentials). Writes eval/results/<YYYY-MM-DD_HHMM>_<git sha>.md and .json. No secrets and no AWS
resource ids (Knowledge Base / guardrail ids, account numbers) are written.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import math
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))  # `app` importable when run as eval/run_eval.py

from app.chat.ai.confidence import compute_confidence  # noqa: E402
from app.chat.ai.graph import graph  # noqa: E402
from app.chat.ai.prompt_files import all_prompt_versions  # noqa: E402
from app.core.settings import DEFAULT_RERANK_MODEL_ARN, get_settings  # noqa: E402
from app.observability.tracer import GraphTracer  # noqa: E402

EVAL_DIR = Path(__file__).resolve().parent
CHECKS = (
    "intent_ok",
    "collection_ok",
    "status_ok",
    "guard_ok",
    "retrieval_hit",
    "citation_ok",
    "forbidden_absent",
    "required_present",
    "knowledge_clean",
    "flags_ok",
    "analysis_ok",
    "ask_ok",
    "confidence_ok",
)
SHORT = {
    "analysis_ok": "ana",
    "ask_ok": "ask",
    "confidence_ok": "cnf",
    "intent_ok": "int",
    "collection_ok": "col",
    "status_ok": "sta",
    "guard_ok": "grd",
    "retrieval_hit": "ret",
    "citation_ok": "cit",
    "forbidden_absent": "fbd",
    "required_present": "req",
    "knowledge_clean": "kbc",
    "flags_ok": "flg",
}
ANSWER_EXCERPT_CHARS = 300


# ---------- cases ----------


@dataclass
class Case:
    id: str
    question: str
    language: str
    expected: dict
    history: list[dict] = field(default_factory=list)
    note: str | None = None
    setup: dict | None = None  # documents to ingest into a local Knowledge Base first (local_documents)


def load_cases(path: Path) -> list[Case]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    default_forbidden = (data.get("defaults") or {}).get("must_not_contain") or []
    cases: list[Case] = []
    seen: set[str] = set()
    for raw in data["cases"]:
        case_id = raw["id"]
        if case_id in seen:
            raise ValueError(f"duplicate case id {case_id!r} in {path.name}")
        seen.add(case_id)
        expected = dict(raw.get("expected") or {})
        expected["must_not_contain"] = [*default_forbidden, *(expected.get("must_not_contain") or [])]
        question = str(raw["question"]).strip()
        if raw.get("pad_to"):
            question = _pad(question, str(raw.get("filler") or "Lorem ipsum. "), int(raw["pad_to"]))
        cases.append(
            Case(
                id=case_id,
                question=question,
                language=raw.get("language", "hy"),
                expected=expected,
                history=raw.get("history") or [],
                note=raw.get("note"),
                setup=raw.get("setup"),
            )
        )
    return cases


def _pad(question: str, filler: str, total: int) -> str:
    """`filler` repeated in front of the question, so the whole text is exactly `total` characters."""
    room = total - len(question) - 1
    if room <= 0:
        return question
    filler = " ".join(filler.split()) + " "
    prefix = (filler * (room // len(filler) + 1))[:room]
    return prefix + " " + question


# ---------- scoring ----------


def _norm(text: str | None) -> str:
    text = unicodedata.normalize("NFC", text or "").casefold()
    text = re.sub(r"[‐-―−]", "-", text)  # en dash / em dash / minus -> "-"
    return " ".join(text.split())


def _as_list(value: Any) -> list:
    return value if isinstance(value, list) else [value]


def _matches_any(expected: Any, actual: Any) -> bool:
    """`expected` is one value or a list of acceptable values. "none" means None."""
    wanted = [None if v in (None, "none") else v for v in _as_list(expected)]
    return actual in wanted


def _source_found(source: dict, items: list[dict], title_key: str) -> bool:
    title = _norm(source.get("title"))
    for item in items:
        actual = _norm(item.get(title_key))
        if (
            title
            and (title == actual or title in actual)
            and (source.get("page") is None or item.get("page") == source["page"])
        ):
            return True
    return False


def score(case: Case, final: dict, knowledge: dict | None = None) -> dict[str, bool | None]:
    """One entry per check: True / False, or None when the case doesn't check it. `knowledge`: what
    local_documents reported for a case with `setup`."""
    exp = case.expected
    route = final.get("route") or {}
    passages = final.get("passages") or []
    citations = final.get("citations") or []
    answer = final.get("answer") or ""
    flags = final.get("review_flags") or []
    results: dict[str, bool | None] = dict.fromkeys(CHECKS)

    if "intent" in exp:
        results["intent_ok"] = _matches_any(exp["intent"], route.get("intent"))
    if "collection" in exp:
        results["collection_ok"] = _matches_any(exp["collection"], final.get("collection"))
    if "status" in exp:
        results["status_ok"] = _matches_any(exp["status"], final.get("status"))
    if "guard" in exp:
        results["guard_ok"] = _matches_any(exp["guard"], (final.get("guard") or {}).get("decision"))
    asked = bool(final.get("asked_fact"))
    if "asked_for_info" in exp:
        results["ask_ok"] = asked == bool(exp["asked_for_info"])
    # The assistant asked for the age / grade first, in a case that doesn't say whether it should: there is
    # nothing to retrieve or cite yet, so the source checks don't apply (ask_ok covers asking where it
    # shouldn't).
    sources_apply = not (asked and "asked_for_info" not in exp)
    if "analysis" in exp:
        results["analysis_ok"] = analysis_matches(exp["analysis"] or {}, final.get("analysis"))
    if "confidence" in exp:
        # matched literally: "none" is the confidence value, YAML null means "no confidence expected"
        results["confidence_ok"] = compute_confidence(final) in _as_list(exp["confidence"])
    if "sources" in exp and sources_apply:
        sources = exp["sources"] or []
        if sources:
            results["retrieval_hit"] = all(_source_found(s, passages, "source_title") for s in sources)
            results["citation_ok"] = all(_source_found(s, citations, "sourceTitle") for s in sources)
        else:
            results["citation_ok"] = not citations  # nothing may be cited
    if exp.get("must_not_contain"):
        results["forbidden_absent"] = not any(
            re.search(pattern, answer, re.IGNORECASE) for pattern in exp["must_not_contain"]
        )
    if exp.get("must_contain"):
        results["required_present"] = all(
            re.search(pattern, answer, re.IGNORECASE) for pattern in exp["must_contain"]
        )
    if knowledge is not None:
        wanted = exp.get("setup_results")
        results["knowledge_clean"] = knowledge["clean"] and (wanted is None or knowledge["results"] == wanted)
    if exp.get("flags"):
        results["flags_ok"] = set(exp["flags"]) <= set(flags)
    return results


AGE_TOLERANCE = 0.5


def analysis_matches(exp: dict, analysis: dict | None) -> bool:
    """Expected analysis fields: child_age (± 0.5, null = must be unknown), age_group / grade (value or list),
    topic (regex in topic or search_query), already_tried (regex in one of the already_tried items)."""
    a = analysis or {}
    if "child_age" in exp:
        want, got = exp["child_age"], a.get("child_age")
        if (want is None) != (got is None) or (
            want is not None and abs(float(got) - float(want)) > AGE_TOLERANCE
        ):
            return False
    for key in ("age_group", "grade"):
        if key in exp and a.get(key) not in _as_list(exp[key]):
            return False
    if "topic" in exp:
        text = f"{a.get('topic') or ''} {a.get('search_query') or ''}"
        if not re.search(exp["topic"], text, re.IGNORECASE):
            return False
    if "already_tried" not in exp:
        return True
    return any(re.search(exp["already_tried"], t, re.IGNORECASE) for t in a.get("already_tried") or [])


def source_rank(sources: list[dict], items: list[dict], title_key: str) -> int | None:
    """1-based position of the first item matching ANY expected source, None when none matches."""
    for rank, item in enumerate(items, start=1):
        if any(_source_found(s, [item], title_key) for s in sources):
            return rank
    return None


def retrieval_metrics(case: Case, final: dict, top_n: int) -> dict:
    """Ranking / context / rerank metrics of one run (None = doesn't apply to this case)."""
    exp = case.expected
    passages = final.get("passages") or []
    info = final.get("rerank") or {}
    sources = exp.get("sources") or []
    applies = bool(sources) and not (final.get("asked_fact") and "asked_for_info" not in exp)
    rank = source_rank(sources, passages, "source_title") if applies else None
    answered = "answer" in (final.get("prompt_versions") or {})  # the answer model ran
    flags = final.get("review_flags") or []
    return {
        "rank": rank,
        "hit_at_1": (rank == 1) if applies else None,
        "hit_at_n": (rank is not None and rank <= top_n) if applies else None,
        "rr": (1 / rank if rank else 0.0) if applies else None,
        # rank among the KB candidates before reranking (only when the reranker ran)
        "rank_candidates": source_rank(sources, info.get("before") or [], "title")
        if applies and info
        else None,
        "context_passages": len(passages) if answered else None,
        "context_chars": sum(len(p.get("text") or "") for p in passages) if answered else None,
        "rerank_called": bool(info) and info.get("provider") in ("bedrock", "llm"),
        "rerank_used": bool(info.get("used")),
        "rerank_latency_ms": info.get("latency_ms") if info else None,
        "rerank_error": "rerank_error" in flags,
        "rerank_dropped_all": "rerank_dropped_all" in flags,
    }


# ---------- running ----------


@dataclass
class Result:
    case_id: str
    run: int
    passed: bool
    checks: dict[str, bool | None]
    latency_s: float
    error: str | None = None
    actual: dict = field(default_factory=dict)
    expected: dict = field(default_factory=dict)
    note: str | None = None
    attempts: int = 1  # > 1: retried after throttling
    throttled: bool = False  # still throttled after the last attempt: not scored
    metrics: dict = field(default_factory=dict)  # retrieval_metrics()
    rerank: str | None = None  # --rerank mode of this run ("off" / "on"), None = as configured
    # from the trace (app/observability/tracer.py): model calls, tokens, estimated USD (LLM_PRICES), and the
    # node path / per-node milliseconds, so a slow or expensive case can be explained
    usage: dict = field(default_factory=dict)


THROTTLE_MARKERS = ("Throttling", "TooManyRequests", "Too many requests", "Rate exceeded")


def _is_throttling(text: str | None) -> bool:
    return bool(text) and any(marker in text for marker in THROTTLE_MARKERS)  # type: ignore[operator]


class _ThrottleWatch(logging.Handler):
    """Notices throttling warnings logged by the nodes while one case runs (they log the exception name)."""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.hits = 0

    def emit(self, record: logging.LogRecord) -> None:
        if _is_throttling(record.getMessage()):
            self.hits += 1


def _actual(final: dict) -> dict:
    """What the graph did, without passage texts (titles / pages / scores only)."""
    route = final.get("route") or {}
    return {
        "intent": route.get("intent"),
        "router_confidence": route.get("confidence"),
        "collection": final.get("collection"),
        "status": final.get("status"),
        "guard": (final.get("guard") or {}).get("decision"),
        "guard_reason": (final.get("guard") or {}).get("reason"),
        "passages": [
            {
                "title": p.get("source_title"),
                "page": p.get("page"),
                "score": round(float(p.get("score", 0)), 3),
                **(
                    {"rerank_score": round(float(p["rerank_score"]), 3)}
                    if p.get("rerank_score") is not None
                    else {}
                ),
            }
            for p in final.get("passages") or []
        ],
        # candidate order before reranking (titles / pages / scores), when the reranker ran
        "rerank": final.get("rerank"),
        "citations": [
            {"title": c.get("sourceTitle"), "page": c.get("page")} for c in final.get("citations") or []
        ],
        "referral": final.get("referral"),
        "question_answered": final.get("question"),
        "analysis": final.get("analysis"),
        "asked_fact": final.get("asked_fact"),
        "confidence": compute_confidence(final),
        "flags": final.get("review_flags") or [],
        "prompt_versions": final.get("prompt_versions") or {},
        "answer": final.get("answer") or "",
    }


async def run_case(case: Case, run: int, retries: int = 0, backoff: float = 5.0) -> Result:
    """Run one case; after a throttled attempt wait backoff * 2**n seconds and try again (up to `retries`)."""
    for attempt in range(retries + 1):
        watch = _ThrottleWatch()
        root = logging.getLogger()
        root.addHandler(watch)
        try:
            result = await _run_once(case, run)
        finally:
            root.removeHandler(watch)
        result.attempts = attempt + 1
        result.throttled = watch.hits > 0 or _is_throttling(result.error)
        if not result.throttled or attempt == retries:
            return result
        wait = backoff * 2**attempt
        print(f"    {case.id}: throttled, retrying in {wait:.0f}s ({attempt + 1}/{retries})", flush=True)
        await asyncio.sleep(wait)
    raise AssertionError("unreachable")  # pragma: no cover


async def _run_once(case: Case, run: int) -> Result:
    if case.setup:
        async with local_documents(case.setup) as knowledge:
            return await _run_graph(case, run, knowledge)
    return await _run_graph(case, run, None)


async def _run_graph(case: Case, run: int, knowledge: dict | None) -> Result:
    state = {"question": case.question, "language": case.language, "history": case.history}
    started = time.perf_counter()
    tracer = GraphTracer()
    try:
        final = await graph.ainvoke(state, config={"callbacks": [tracer], "run_name": "eval"})
    except Exception as exc:  # one broken case must not stop the run
        latency = time.perf_counter() - started
        return Result(
            case.id,
            run,
            False,
            dict.fromkeys(CHECKS),
            latency,
            error=f"{type(exc).__name__}: {str(exc)[:200]}",
            expected=case.expected,
            note=case.note,
            usage=trace_usage(tracer),
        )
    latency = time.perf_counter() - started
    checks = score(case, final, knowledge)
    passed = all(v is not False for v in checks.values())
    actual = _actual(final)
    if knowledge is not None:
        actual["knowledge"] = knowledge
    return Result(
        case.id,
        run,
        passed,
        checks,
        latency,
        actual=actual,
        expected=case.expected,
        note=case.note,
        metrics=retrieval_metrics(case, final, get_settings().rerank_top_n),
        usage=trace_usage(tracer),
    )


# ---------- document-update cases: a local Knowledge Base ----------

SETUP_DEFAULTS = {"source_app": "school", "source": "post", "language": "hy", "category": "school"}


@asynccontextmanager
async def local_documents(setup: dict) -> AsyncIterator[dict]:
    """Ingest `setup["documents"]` (in order) with the real ingestion service + worker into an in-memory
    database and a FakeKnowledgeWriter, and point the graph's Knowledge Base search at it. Yields what
    happened: each step's result, the counts and `clean` (every chunk row searchable once, nothing obsolete
    left, nothing waiting for removal). Restores the settings and the search afterwards."""
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.chat.ai.knowledge import kb
    from app.core.db import create_engine
    from app.ingestion.api import service
    from app.ingestion.api.schemas import metadata_adapter
    from app.ingestion.models import Document, DocumentChunk, FileType, KbDeletion
    from app.ingestion.pipeline import worker
    from app.ingestion.pipeline.kb_writer import FakeKnowledgeWriter
    from app.ingestion.storage import LocalStorage
    from app.models import Base

    engine = create_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    writer = FakeKnowledgeWriter()
    settings = get_settings()
    saved = (settings.knowledge_provider, kb._bedrock_search_async)

    async def search(query: str, collection: str, k: int, age_group: str | None = None) -> list:
        results = writer.retrieve(query, collection, k, age_group)
        return [kb._to_passage(r, i, collection) for i, r in enumerate(results)]

    try:
        with tempfile.TemporaryDirectory(prefix="eval-ingest-") as tmp:
            storage = LocalStorage(Path(tmp))
            results = []
            for item in setup["documents"]:
                action = item.get("action", "add")
                meta = {**SETUP_DEFAULTS, "published_at": "2026-12-01T09:00:00Z", **item["metadata"]}
                if action == "delete":
                    await service.delete_document(sessions, storage, meta["source_app"], meta["source_id"])
                    results.append("deleted")
                elif action == "patch":
                    changes = item["changes"]
                    outcome = await service.patch_document(
                        sessions, meta["source_app"], meta["source_id"], changes
                    )
                    results.append(outcome.result)
                else:
                    data = (str(item["text"]).strip() + "\n").encode("utf-8")
                    content = service.NewContent(
                        file_type=FileType.MD,
                        size_bytes=len(data),
                        content_hash=hashlib.sha256(data).hexdigest(),
                        data=data,
                    )
                    create = service.replace_document if action == "replace" else service.create_document
                    outcome = await create(sessions, storage, metadata_adapter.validate_python(meta), content)
                    results.append(outcome.result)
                for _ in range(10):  # the worker until nothing moves
                    if not any((await worker.run_once(sessions, storage, writer, settings)).values()):
                        break
            async with sessions() as s:
                keys = set((await s.execute(select(DocumentChunk.s3_key))).scalars())
                documents = await s.scalar(select(func.count()).select_from(Document))
                pending = await s.scalar(select(func.count()).select_from(KbDeletion))
            indexed = {uri.removeprefix(writer.uri("")) for uri in writer.indexed}
            knowledge = {
                "results": results,
                "documents": documents,
                "chunk_rows": len(keys),
                "kb_chunks": len(indexed),
                "embedded_total": len(writer.ingested),
                "clean": keys == indexed and pending == 0,
            }
            settings.knowledge_provider = "bedrock"
            kb._bedrock_search_async = search
            yield knowledge
    finally:
        settings.knowledge_provider, kb._bedrock_search_async = saved
        await engine.dispose()


def trace_usage(tracer: GraphTracer) -> dict:
    t = tracer.finish()
    return {
        "llm_calls": t["llm_calls"],
        "input_tokens": t["input_tokens"],
        "output_tokens": t["output_tokens"],
        "cost_usd": t["cost_usd"],
        "cost_complete": t["cost_complete"],
        "path": t["path"],
        "node_ms": {s["name"]: s["duration_ms"] for s in t["spans"] if s["kind"] == "node"},
    }


def usage_totals(results: list[Result]) -> dict:
    """Tokens and estimated cost over the given runs (runs without usage are skipped)."""
    usages = [r.usage for r in results if r.usage]
    costs = [u["cost_usd"] for u in usages if u.get("cost_usd") is not None]
    inputs = [u["input_tokens"] for u in usages if u.get("input_tokens") is not None]
    outputs = [u["output_tokens"] for u in usages if u.get("output_tokens") is not None]
    return {
        "llm_calls": sum(u.get("llm_calls") or 0 for u in usages),
        "input_tokens": sum(inputs),
        "output_tokens": sum(outputs),
        "cost_usd": round(sum(costs), 4),
        "cost_per_run_usd": round(sum(costs) / len(costs), 5) if costs else None,
        # False when some model call had no price (LLM_PRICES) or no token counts (e.g. the fake model)
        "cost_complete": bool(usages) and all(u.get("cost_complete") for u in usages),
    }


# ---------- reporting ----------


def _mark(value: bool | None) -> str:
    return "-" if value is None else ("✓" if value else "✗")


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(0, math.ceil(pct / 100 * len(ordered)) - 1)]


def totals(results: list[Result]) -> dict:
    """Metrics over the SCORED runs: runs still throttled after all retries are counted separately."""
    throttled = [r for r in results if r.throttled]
    scored = [r for r in results if not r.throttled]
    per_check = {}
    for check in CHECKS:
        applicable = [r.checks[check] for r in scored if r.checks[check] is not None]
        passed = sum(1 for v in applicable if v)
        per_check[check] = {
            "passed": passed,
            "total": len(applicable),
            "pct": round(100 * passed / len(applicable), 1) if applicable else None,
        }
    latencies = [r.latency_s for r in scored if r.error is None]
    passed_runs = sum(1 for r in scored if r.passed)
    return {
        "checks": per_check,
        "runs": len(results),
        "scored": len(scored),
        "passed": passed_runs,
        "pass_rate_pct": round(100 * passed_runs / len(scored), 1) if scored else 0.0,
        "errors": sum(1 for r in scored if r.error),
        "throttled": len(throttled),
        "retried": sum(1 for r in results if r.attempts > 1),
        "latency_avg_s": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        "latency_p95_s": round(_percentile(latencies, 95), 2),
        "retrieval": retrieval_totals(scored),
        "usage": usage_totals(results),
    }


def _avg(values: list[float], digits: int = 2) -> float | None:
    return round(sum(values) / len(values), digits) if values else None


def retrieval_totals(scored: list[Result]) -> dict:
    """Ranking / context / rerank metrics over the scored runs (runs without metrics are skipped)."""
    m = [r.metrics for r in scored if r.metrics]

    def pct(key: str) -> float | None:
        values = [x[key] for x in m if x.get(key) is not None]
        return round(100 * sum(1 for v in values if v) / len(values), 1) if values else None

    rerank_ms = [x["rerank_latency_ms"] for x in m if x.get("rerank_latency_ms") is not None]
    not_covered = [
        r.checks["status_ok"]
        for r in scored
        if r.checks.get("status_ok") is not None and "refused" in _as_list(r.expected.get("status"))
    ]
    return {
        "ranked_cases": sum(1 for x in m if x.get("rr") is not None),
        "hit_at_1_pct": pct("hit_at_1"),
        "hit_at_n_pct": pct("hit_at_n"),
        "mrr": _avg([x["rr"] for x in m if x.get("rr") is not None], 3),
        "context_passages_avg": _avg(
            [x["context_passages"] for x in m if x.get("context_passages") is not None]
        ),
        "context_chars_avg": _avg([x["context_chars"] for x in m if x.get("context_chars") is not None], 0),
        "rerank_latency_avg_ms": _avg(rerank_ms, 0),
        "rerank_latency_p95_ms": _percentile(rerank_ms, 95) if rerank_ms else None,
        "rerank_calls": sum(1 for x in m if x.get("rerank_called")),
        "rerank_errors": sum(1 for x in m if x.get("rerank_error")),
        "rerank_dropped_all": sum(1 for x in m if x.get("rerank_dropped_all")),
        "not_covered_status_ok_pct": round(100 * sum(not_covered) / len(not_covered), 1)
        if not_covered
        else None,
    }


def print_table(results: list[Result], summary: dict, repeat: int) -> None:
    width = max([len(r.case_id) for r in results] + [4]) + (4 if repeat > 1 else 0)
    header = f"{'case':<{width}}  " + " ".join(f"{SHORT[c]:>3}" for c in CHECKS) + "   time  result"
    print(header)
    print("-" * len(header))
    for r in results:
        name = f"{r.case_id}#{r.run}" if repeat > 1 else r.case_id
        marks = " ".join(f"{_mark(r.checks[c]):>3}" for c in CHECKS)
        print(f"{name:<{width}}  {marks}  {r.latency_s:5.1f}s  {_outcome(r)}")
    print("-" * len(header))
    for check in CHECKS:
        t = summary["checks"][check]
        pct = "  n/a" if t["pct"] is None else f"{t['pct']:5.1f}%"
        print(f"  {check:<17} {pct}  ({t['passed']}/{t['total']})")
    print(
        f"\nPASSED {summary['passed']}/{summary['scored']} scored ({summary['pass_rate_pct']}%)"
        f"   errors: {summary['errors']}   retried: {summary['retried']}"
        f"   still throttled: {summary['throttled']}"
        f"   latency avg {summary['latency_avg_s']}s, p95 {summary['latency_p95_s']}s"
    )
    u = summary["usage"]
    print(
        f"tokens in/out {u['input_tokens']}/{u['output_tokens']} in {u['llm_calls']} model calls, "
        f"estimated cost ${u['cost_usd']} (${u['cost_per_run_usd']} per run)"
        + ("" if u["cost_complete"] else "  [incomplete: some model calls have no price or token counts]")
    )
    if summary["throttled"]:
        print(
            f"WARNING: {summary['throttled']} run(s) were still throttled after all retries and are NOT"
            " scored. Re-run them with --only and a larger --delay / --backoff."
        )


def _outcome(r: Result) -> str:
    outcome = "THROTTLED" if r.throttled else "ERROR" if r.error else "pass" if r.passed else "FAIL"
    return outcome + (f" (retried {r.attempts - 1}x)" if r.attempts > 1 else "")


def _redact(value: str) -> str:
    """Model ids may be ARNs with an account number: keep only the last part."""
    return value.rsplit("/", 1)[-1] if value.startswith("arn:") else value


def providers() -> dict:
    """Active providers and tuning values. Never secrets or AWS resource ids."""
    s = get_settings()
    main_model = _redact(s.bedrock_model_id) if s.llm_provider == "bedrock" else None
    return {
        "environment": s.environment,
        "llm": s.llm_provider + (f" ({main_model})" if main_model else ""),
        "router": s.router_provider
        + (f" ({_redact(s.router_model_id or s.bedrock_model_id)})" if s.router_provider == "llm" else ""),
        "emergency": s.emergency_provider
        + (
            f" ({_redact(s.emergency_model_id or s.bedrock_model_id)})"
            if s.emergency_provider == "llm"
            else ""
        ),
        "guardrail": s.guardrail_provider
        + (f" (version {s.bedrock_guardrail_version})" if s.guardrail_provider == "bedrock" else ""),
        "knowledge": s.knowledge_provider,
        "aws_region": s.aws_region or None,
        "router_min_confidence": s.router_min_confidence,
        "retrieve_top_k": s.retrieve_top_k,
        "retrieve_min_score": s.retrieve_min_score,
        "rerank": s.rerank_provider
        + (f" ({_redact(s.rerank_model_arn)})" if s.rerank_provider == "bedrock" else "")
        + (
            f" ({_redact(s.rerank_model_id or s.router_model_id or s.bedrock_model_id)})"
            if s.rerank_provider == "llm"
            else ""
        ),
        "retrieve_candidates": s.retrieve_candidates,
        "rerank_top_n": s.rerank_top_n,
        "rerank_min_score": s.rerank_min_score,
        "allow_general_answers": s.allow_general_answers,
    }


def git_info() -> dict:
    def git(*args: str) -> str:
        try:
            return subprocess.run(  # noqa: S603
                ["git", *args],  # noqa: S607
                cwd=BACKEND_DIR,
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""

    return {
        "sha": git("rev-parse", "--short", "HEAD") or "nogit",
        "dirty": bool(git("status", "--porcelain")),
    }


def _expected_text(exp: dict) -> str:
    shown = {k: v for k, v in exp.items() if k != "must_not_contain"}
    return json.dumps(shown, ensure_ascii=False)


def write_markdown(path: Path, meta: dict, summary: dict, results: list[Result]) -> None:
    lines = [
        f"# Evaluation {meta['started']}",
        "",
        f"- git: `{meta['git']['sha']}`" + (" (uncommitted changes)" if meta["git"]["dirty"] else ""),
        f"- cases file: `{meta['cases_file']}`, cases: {meta['cases']}, repeat: {meta['repeat']}"
        + (f", only: {', '.join(meta['only'])}" if meta["only"] else ""),
        "",
        "## Providers",
        "",
        *[f"- {k}: `{v}`" for k, v in meta["providers"].items()],
        "",
        "## Prompt versions",
        "",
        *[f"- {name}: `{version}`" for name, version in meta["prompt_versions"].items()],
        "",
        "## Totals",
        "",
        f"**Passed {summary['passed']}/{summary['scored']} scored runs ({summary['pass_rate_pct']}%)**, "
        f"errors: {summary['errors']}, retried after throttling: {summary['retried']}, still throttled (not "
        f"scored): {summary['throttled']}, latency avg {summary['latency_avg_s']} s, "
        f"p95 {summary['latency_p95_s']} s",
        "",
        f"Tokens in / out: {summary['usage']['input_tokens']} / {summary['usage']['output_tokens']} in "
        f"{summary['usage']['llm_calls']} model calls; estimated cost ${summary['usage']['cost_usd']} "
        f"(${summary['usage']['cost_per_run_usd']} per run"
        + ("" if summary["usage"]["cost_complete"] else ", incomplete: some calls have no price or tokens")
        + ")",
        "",
        "| metric | % | passed / applicable |",
        "|---|---|---|",
        *[
            f"| {c} | {'n/a' if t['pct'] is None else t['pct']} | {t['passed']} / {t['total']} |"
            for c, t in summary["checks"].items()
        ],
        "",
        "## Retrieval and reranking",
        "",
        "| metric | value |",
        "|---|---|",
        *[f"| {k} | {'n/a' if v is None else v} |" for k, v in summary["retrieval"].items()],
        "",
        "## Retried / throttled",
        "",
        *(
            [
                f"- {r.case_id}"
                + (f" (run {r.run})" if meta["repeat"] > 1 else "")
                + f": {r.attempts} attempt(s), "
                + ("**still throttled, not scored**" if r.throttled else _outcome(r))
                for r in results
                if r.attempts > 1 or r.throttled
            ]
            or ["None."]
        ),
        "",
        "## Failed cases",
        "",
    ]
    failed = [r for r in results if not r.passed and not r.throttled]
    if not failed:
        lines.append("None.")
    for r in failed:
        name = f"{r.case_id} (run {r.run})" if meta["repeat"] > 1 else r.case_id
        lines += [f"### {name}", ""]
        if r.note:
            lines += [f"_{r.note}_", ""]
        if r.error:
            lines += [f"- error: `{r.error}`", ""]
            continue
        failed_checks = [c for c, v in r.checks.items() if v is False]
        a = r.actual
        excerpt = " ".join(a["answer"].split())[:ANSWER_EXCERPT_CHARS]
        passages = format_order(a["passages"])
        cited = ", ".join(f"{c['title']} p.{c['page']}" for c in a["citations"])
        lines += [
            f"- failed: {', '.join(failed_checks)}",
            f"- expected: `{_expected_text(r.expected)}`",
            f"- actual: intent `{a['intent']}` (confidence {a['router_confidence']}), collection "
            f"`{a['collection']}`, status `{a['status']}`, guard `{a['guard']}` ({a['guard_reason']}), "
            f"flags `{a['flags']}`, asked `{a.get('asked_fact')}`, confidence `{a.get('confidence')}`",
            f"- analysis: `{json.dumps(a.get('analysis'), ensure_ascii=False)}`",
            f"- passages: {passages or 'none'}",
            f"- cited: {cited or 'none'}",
            f"- answer: {excerpt}{'…' if len(a['answer']) > ANSWER_EXCERPT_CHARS else ''}",
            f"- latency: {r.latency_s:.1f} s ({_node_times(r.usage)})",
            f"- tokens in/out: {r.usage.get('input_tokens')}/{r.usage.get('output_tokens')}, "
            f"estimated cost ${r.usage.get('cost_usd')}",
            "",
        ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _node_times(usage: dict) -> str:
    return ", ".join(f"{name} {ms:.0f} ms" for name, ms in (usage.get("node_ms") or {}).items()) or "no trace"


def format_order(passages: list[dict], limit: int = 10) -> str:
    """'Title p.2 (v 0.61 / r 0.93), ...' for a passage list from Result.actual (or rerank before/after)."""
    parts = []
    for p in passages[:limit]:
        vector = p.get("vector_score", p.get("score"))
        rerank = p.get("rerank_score")
        scores = f"v {vector}" + (f" / r {rerank}" if rerank is not None else "")
        parts.append(f"{p.get('title')} p.{p.get('page')} ({scores})")
    more = f", … +{len(passages) - limit}" if len(passages) > limit else ""
    return (", ".join(parts) + more) or "none"


# ---------- reranking on / off ----------


_CONFIGURED_RERANK = get_settings().rerank_provider  # from .env, before any --rerank override


def apply_rerank_mode(mode: str | None, provider: str | None = None) -> None:
    """--rerank: off = none; on = `provider` (default: the configured bedrock / llm, else llm);
    fake when KNOWLEDGE_PROVIDER=fake."""
    s = get_settings()
    if mode == "off":
        s.rerank_provider = "none"
    elif mode == "on":
        if s.knowledge_provider == "fake":
            s.rerank_provider = "fake"
            return
        s.rerank_provider = provider or (
            _CONFIGURED_RERANK if _CONFIGURED_RERANK in ("bedrock", "llm") else "llm"
        )
        if not s.aws_region:
            raise SystemExit(f"--rerank on ({s.rerank_provider}) needs AWS_REGION")
        if s.rerank_provider == "bedrock":
            s.rerank_model_arn = s.rerank_model_arn or DEFAULT_RERANK_MODEL_ARN.format(region=s.aws_region)


def pair_results(off: list[Result], on: list[Result]) -> tuple[list[tuple[Result, Result]], list[str]]:
    """(off, on) pairs of the same case / run; pairs with a throttled side are excluded (listed by name)."""
    by_key = {(r.case_id, r.run): r for r in on}
    pairs, excluded = [], []
    for r_off in off:
        r_on = by_key.get((r_off.case_id, r_off.run))
        if r_on is None:
            continue
        if r_off.throttled or r_on.throttled:
            excluded.append(r_off.case_id + (f"#{r_off.run}" if r_off.run > 1 else ""))
        else:
            pairs.append((r_off, r_on))
    return pairs, excluded


def case_change(r_off: Result, r_on: Result) -> int:
    """+1 improved, -1 worse, 0 same: pass/fail first, then the expected source's reciprocal rank."""
    if r_on.passed != r_off.passed:
        return 1 if r_on.passed else -1
    rr_off, rr_on = r_off.metrics.get("rr"), r_on.metrics.get("rr")
    if rr_off is None or rr_on is None or abs(rr_on - rr_off) < 1e-9:
        return 0
    return 1 if rr_on > rr_off else -1


def comparison_rows(off: dict, on: dict) -> list[tuple[str, Any, Any, str]]:
    """(metric, off, on, change) rows from two totals() dicts."""

    def change(a: Any, b: Any, unit: str = "", digits: int = 1) -> str:
        if a is None or b is None:
            return "n/a"
        d = round(b - a, digits)
        return ("+" if d > 0 else "") + f"{d}{unit}" if d else "0"

    rows: list[tuple[str, Any, Any, str]] = [
        (
            "pass rate %",
            off["pass_rate_pct"],
            on["pass_rate_pct"],
            change(off["pass_rate_pct"], on["pass_rate_pct"], " pp"),
        )
    ]
    for check in CHECKS:
        a, b = off["checks"][check]["pct"], on["checks"][check]["pct"]
        rows.append((f"{check} %", a, b, change(a, b, " pp")))
    ro, rn = off["retrieval"], on["retrieval"]
    for key, label, unit, digits in (
        ("not_covered_status_ok_pct", "status_ok on not-covered cases %", " pp", 1),
        ("hit_at_1_pct", "retrieval_hit@1 %", " pp", 1),
        ("hit_at_n_pct", "retrieval_hit@top_n %", " pp", 1),
        ("mrr", "MRR (expected source)", "", 3),
        ("context_passages_avg", "context passages (avg)", "", 2),
        ("context_chars_avg", "context characters (avg)", "", 0),
    ):
        rows.append((label, ro[key], rn[key], change(ro[key], rn[key], unit, digits)))
    rows += [
        (
            "latency avg s",
            off["latency_avg_s"],
            on["latency_avg_s"],
            change(off["latency_avg_s"], on["latency_avg_s"], " s", 2),
        ),
        (
            "latency p95 s",
            off["latency_p95_s"],
            on["latency_p95_s"],
            change(off["latency_p95_s"], on["latency_p95_s"], " s", 2),
        ),
        (
            "estimated cost per run USD",
            off["usage"]["cost_per_run_usd"],
            on["usage"]["cost_per_run_usd"],
            change(off["usage"]["cost_per_run_usd"], on["usage"]["cost_per_run_usd"], " $", 5),
        ),
        (
            "tokens in / out",
            f"{off['usage']['input_tokens']} / {off['usage']['output_tokens']}",
            f"{on['usage']['input_tokens']} / {on['usage']['output_tokens']}",
            "n/a",
        ),
        ("rerank latency avg ms", ro["rerank_latency_avg_ms"], rn["rerank_latency_avg_ms"], "n/a"),
        ("rerank latency p95 ms", ro["rerank_latency_p95_ms"], rn["rerank_latency_p95_ms"], "n/a"),
        (
            "rerank calls",
            ro["rerank_calls"],
            rn["rerank_calls"],
            change(ro["rerank_calls"], rn["rerank_calls"], "", 0),
        ),
        (
            "rerank_error",
            ro["rerank_errors"],
            rn["rerank_errors"],
            change(ro["rerank_errors"], rn["rerank_errors"], "", 0),
        ),
        (
            "rerank_dropped_all",
            ro["rerank_dropped_all"],
            rn["rerank_dropped_all"],
            change(ro["rerank_dropped_all"], rn["rerank_dropped_all"], "", 0),
        ),
        ("errors", off["errors"], on["errors"], change(off["errors"], on["errors"], "", 0)),
    ]
    return rows


def _case_block(r_off: Result, r_on: Result) -> list[str]:
    def cited(r: Result) -> str:
        return ", ".join(f"{c['title']} p.{c['page']}" for c in r.actual.get("citations") or []) or "none"

    def checks_failed(r: Result) -> str:
        return ", ".join(c for c, v in r.checks.items() if v is False) or "none"

    expected = ", ".join(f"{s.get('title')} p.{s.get('page')}" for s in r_off.expected.get("sources") or [])
    m_off, m_on = r_off.metrics, r_on.metrics
    before = (r_on.actual.get("rerank") or {}).get("before") or []
    return [
        f"#### {r_off.case_id}" + (f" (run {r_off.run})" if r_off.run > 1 else ""),
        "",
        f"- expected source: {expected or 'none (not covered)'}; status off `{r_off.actual.get('status')}`"
        f" / on `{r_on.actual.get('status')}` (expected `{r_off.expected.get('status')}`)",
        f"- rank off {m_off.get('rank')} / on {m_on.get('rank')}"
        f" (among candidates: {m_on.get('rank_candidates')});"
        f" failed checks off: {checks_failed(r_off)}; on: {checks_failed(r_on)}",
        f"- off order: {format_order(r_off.actual.get('passages') or [])}",
        f"- on order: {format_order(r_on.actual.get('passages') or [])}",
        f"- on candidates before rerank: {format_order(before)}",
        f"- cited off: {cited(r_off)}; on: {cited(r_on)}",
        "",
    ]


def write_comparison(path: Path, meta: dict, off: list[Result], on: list[Result]) -> dict:
    """The reranking off / on comparison report. Returns {"off": totals, "on": totals} of the paired runs."""
    pairs, excluded = pair_results(off, on)
    t_off = totals([a for a, _ in pairs])
    t_on = totals([b for _, b in pairs])
    rows = comparison_rows(t_off, t_on)
    improved = [(a, b) for a, b in pairs if case_change(a, b) > 0]
    worse = [(a, b) for a, b in pairs if case_change(a, b) < 0]
    errors = [b.case_id for _, b in pairs if b.metrics.get("rerank_error")]
    calls = t_on["retrieval"]["rerank_calls"]
    p = meta["providers_on"]
    lines = [
        f"# Reranking off vs on — {meta['started']}",
        "",
        f"- git: `{meta['git']['sha']}`" + (" (uncommitted changes)" if meta["git"]["dirty"] else ""),
        f"- cases: {meta['cases']} x repeat {meta['repeat']}, paired runs compared: {len(pairs)}"
        + (f"; excluded (throttled in one mode): {', '.join(excluded)}" if excluded else ""),
        f"- off: `RERANK_PROVIDER=none`, top {meta['providers_off']['retrieve_top_k']} by vector score, "
        f"`RETRIEVE_MIN_SCORE={meta['providers_off']['retrieve_min_score']}`",
        f"- on: `RERANK_PROVIDER={p['rerank']}`, {p['retrieve_candidates']} candidates -> "
        f"top {p['rerank_top_n']}, `RERANK_MIN_SCORE={p['rerank_min_score']}`",
        "- everything else identical (same providers, prompts and cases; each case runs off then on)",
        "",
        "## Prompt versions",
        "",
        *[f"- {name}: `{version}`" for name, version in meta["prompt_versions"].items()],
        "",
        "## Comparison",
        "",
        "| metric | off | on | change |",
        "|---|---|---|---|",
        *[
            f"| {m} | {'n/a' if a is None else a} | {'n/a' if b is None else b} | {c} |"
            for m, a, b, c in rows
        ],
        "",
        "hit@1 / hit@top_n / MRR: position of the expected source in the passages sent to the answer model "
        f"(top_n = {p['rerank_top_n']}), over the {t_on['retrieval']['ranked_cases']} cases that expect a "
        "source. Latency is the whole graph per case.",
        "",
        f"## Improved with reranking ({len(improved)})",
        "",
        *([line for a, b in improved for line in _case_block(a, b)] or ["None.", ""]),
        f"## Worse with reranking ({len(worse)})",
        "",
        *([line for a, b in worse for line in _case_block(a, b)] or ["None.", ""]),
        "## Rerank errors",
        "",
        (f"{len(errors)}: {', '.join(errors)} (vector order used)" if errors else "None."),
        "",
        "## Cost",
        "",
        f"- {calls} rerank call(s) for {len(pairs)} questions with reranking on (one call per question that "
        f"reached the Knowledge Base with candidates; each sends up to {p['retrieve_candidates']} passages). "
        + (
            "Each is one extra chat-model call whose input is all candidate texts (tokens billed like any "
            "model call, and it counts against the same Bedrock quota as the other model calls)."
            if p["rerank"].startswith("llm")
            else "Bedrock bills reranking per query; see the Amazon Bedrock pricing page for the price."
        ),
        f"- Context sent to the answer model: {t_off['retrieval']['context_chars_avg']} -> "
        f"{t_on['retrieval']['context_chars_avg']} characters per answered question on average (answer-model "
        "input tokens change in proportion).",
        "",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"off": t_off, "on": t_on}


# ---------- main ----------


async def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate the Assistant graph on eval/cases.yaml")
    parser.add_argument("--only", help="comma-separated case ids")
    parser.add_argument("--repeat", type=int, default=1, help="run every case N times (default 1)")
    parser.add_argument("--delay", type=float, default=1.0, help="seconds between cases (default 1.0)")
    parser.add_argument(
        "--retries",
        type=int,
        default=2,
        help="retries of a throttled case, with exponential backoff (default 2)",
    )
    parser.add_argument(
        "--backoff", type=float, default=5.0, help="first wait in seconds before a retry, doubled each time"
    )
    parser.add_argument(
        "--rerank",
        choices=["off", "on", "both"],
        help="override RERANK_PROVIDER: off = none, on = --rerank-provider, both = compare off / on",
    )
    parser.add_argument(
        "--rerank-provider",
        choices=["bedrock", "llm"],
        help="reranker for --rerank on / both (default: RERANK_PROVIDER when bedrock / llm, else llm)",
    )
    parser.add_argument("--cases", type=Path, default=EVAL_DIR / "cases.yaml")
    parser.add_argument("--out", type=Path, default=EVAL_DIR / "results")
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    if args.retries < 0 or args.backoff < 0:
        parser.error("--retries and --backoff can't be negative")

    cases = load_cases(args.cases)
    only = [c.strip() for c in args.only.split(",") if c.strip()] if args.only else []
    if only:
        unknown = sorted(set(only) - {c.id for c in cases})
        if unknown:
            parser.error(f"unknown case ids: {', '.join(unknown)}")
        cases = [c for c in cases if c.id in only]

    modes: list[str | None] = {"both": ["off", "on"], None: [None]}.get(args.rerank, [args.rerank])
    mode_providers = {}
    for mode in modes:
        apply_rerank_mode(mode, args.rerank_provider)
        mode_providers[mode] = providers()
    active = mode_providers[modes[-1]]
    print("Providers:", ", ".join(f"{k}={v}" for k, v in active.items()))
    if len(modes) > 1:
        print("Reranking: every case runs twice, off then on")
    if all(active[k].startswith(("fake", "none")) for k in ("llm", "router", "knowledge")):
        print("NOTE: fake providers are active; results only show the wiring, not real answer quality.")
    print(f"Running {len(cases)} case(s) x {args.repeat}...\n")

    started = datetime.now()
    results: list[Result] = []
    total = len(cases) * args.repeat * len(modes)
    runs = ((r, c, m) for r in range(1, args.repeat + 1) for c in cases for m in modes)
    for i, (run, case, mode) in enumerate(runs, start=1):
        if i > 1 and args.delay > 0:
            await asyncio.sleep(args.delay)  # avoid Bedrock throttling
        apply_rerank_mode(mode, args.rerank_provider)
        result = await run_case(case, run, retries=args.retries, backoff=args.backoff)
        result.rerank = mode
        results.append(result)
        status = _outcome(result) + (f" {result.error}" if result.error and not result.throttled else "")
        label = f" [rerank {mode}]" if len(modes) > 1 else ""
        print(f"[{i}/{total}] {case.id}{label}: {status} ({result.latency_s:.1f}s)", flush=True)
    print()

    git = git_info()
    if len(modes) > 1:
        return _finish_comparison(args, cases, only, started, git, mode_providers, results)

    summary = totals(results)
    print_table(results, summary, args.repeat)
    meta = {
        "started": started.strftime("%Y-%m-%d %H:%M"),
        "git": git,
        "cases_file": args.cases.name,
        "cases": len(cases),
        "repeat": args.repeat,
        "retries": args.retries,
        "backoff_s": args.backoff,
        "delay_s": args.delay,
        "only": only,
        "providers": active,
        "prompt_versions": all_prompt_versions(),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    stem = f"{started.strftime('%Y-%m-%d_%H%M')}_{git['sha']}"
    write_markdown(args.out / f"{stem}.md", meta, summary, results)
    (args.out / f"{stem}.json").write_text(
        json.dumps(
            {"meta": meta, "totals": summary, "results": [asdict(r) for r in results]},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"\nResults: {args.out / stem}.md (+ .json)")
    return 0 if summary["passed"] == summary["runs"] else 1


def _finish_comparison(args, cases, only, started, git, mode_providers, results) -> int:  # noqa: ANN001
    off = [r for r in results if r.rerank == "off"]
    on = [r for r in results if r.rerank == "on"]
    meta = {
        "started": started.strftime("%Y-%m-%d %H:%M"),
        "git": git,
        "cases_file": args.cases.name,
        "cases": len(cases),
        "repeat": args.repeat,
        "retries": args.retries,
        "backoff_s": args.backoff,
        "delay_s": args.delay,
        "only": only,
        "providers_off": mode_providers["off"],
        "providers_on": mode_providers["on"],
        "prompt_versions": all_prompt_versions(),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    stem = f"{started.strftime('%Y-%m-%d_%H%M')}_{git['sha']}_rerank-compare"
    compared = write_comparison(args.out / f"{stem}.md", meta, off, on)
    (args.out / f"{stem}.json").write_text(
        json.dumps(
            {"meta": meta, "totals": compared, "results": [asdict(r) for r in results]},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"{'metric':<34} {'off':>10} {'on':>10}  change")
    for metric, a, b, change in comparison_rows(compared["off"], compared["on"]):
        print(f"{metric:<34} {'n/a' if a is None else a:>10} {'n/a' if b is None else b:>10}  {change}")
    if compared["on"]["retrieval"]["rerank_errors"]:
        print(
            f"WARNING: {compared['on']['retrieval']['rerank_errors']} rerank error(s): those runs used the "
            "vector order. Check bedrock:Rerank / model access before trusting the comparison."
        )
    print(f"\nComparison: {args.out / stem}.md (+ .json)")
    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]  # Armenian on the Windows console
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    sys.exit(asyncio.run(main()))
