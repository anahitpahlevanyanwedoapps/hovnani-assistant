"""Demo: replacing a document changes the answer, and sending it again creates no duplicates.

    uv run python eval/demo_document_update.py         # the models in backend/.env answer (Bedrock: cents)
    uv run python eval/demo_document_update.py --fake  # no AWS at all; the fake model's answer is canned,
                                                       # so look at the retrieved passages instead

What is real: the ingestion API (POST / PUT through the FastAPI app), the worker (chunk, reuse unchanged
chunks, remove obsolete ones, upload, poll) and the chat graph (guardrails, route, analyze, retrieve, rerank,
answer). What is a stand-in: the Knowledge Base. The fake writer keeps the uploaded chunk files in memory,
and the chat's search reads them through FakeKnowledgeWriter.retrieve (Bedrock Retrieve's result shape,
filtered by collection, scored by word overlap instead of vectors). The database is in memory and the files
go to a temp folder: backend/data is never touched.

Writes eval/results/<date>_<time>_document-update-demo.md and prints the same report.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent
RESULTS_DIR = Path(__file__).resolve().parent / "results"
FAKE_PROVIDERS = {
    "LLM_PROVIDER": "fake",
    "GUARDRAIL_PROVIDER": "none",
    "EMERGENCY_PROVIDER": "fake",
    "ROUTER_PROVIDER": "fake",
    "RERANK_PROVIDER": "none",
}

if __name__ == "__main__":  # before anything reads the settings
    sys.path.insert(0, str(BACKEND_DIR))  # `app` importable when run as eval/demo_document_update.py
    os.environ["DATABASE_URL"] = "sqlite+aiosqlite://"  # in memory: never backend/data
    os.environ["INGEST_WORKER_ENABLED"] = "false"
    if "--fake" in sys.argv:
        os.environ.update(FAKE_PROVIDERS)

from httpx import AsyncClient  # noqa: E402
from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker  # noqa: E402

from app.chat.ai.knowledge import kb  # noqa: E402
from app.core.settings import get_settings  # noqa: E402
from app.ingestion.models import Document, DocumentChunk, KbDeletion  # noqa: E402
from app.ingestion.pipeline import worker  # noqa: E402
from app.ingestion.pipeline.kb_writer import FakeKnowledgeWriter  # noqa: E402
from app.ingestion.storage import LocalStorage  # noqa: E402

# 300 characters per chunk (instead of 1000) so that every paragraph is its own chunk and the reuse of the
# unchanged ones is visible
DEMO_CHUNK_MAX_CHARS = 300
QUESTION = "How long should my 2-year-old sleep during the day, and when should the daytime nap start?"
OLD_FACT, NEW_FACT = "13:00", "14:00"

INTRO = (
    "Most children between one and three years old still need sleep during the day. A regular daytime "
    "nap helps a toddler stay calm in the afternoon and fall asleep more easily at night."
)
NAP_V1 = (
    "How long and when: a 2-year-old usually needs one daytime nap of about two hours. Start the nap "
    "around 13:00, right after lunch, and let the child wake up on their own."
)
NAP_V2 = (
    "How long and when: a 2-year-old usually needs one daytime nap of one to one and a half hours. Start "
    "the nap no later than 14:00 and wake the child by 15:30, so that bedtime in the evening is not "
    "pushed later."
)
SIGNS = (
    "Signs of tiredness: rubbing the eyes, yawning, losing interest in toys or becoming fussy mean it is "
    "time for the nap. Put the child down at the first signs, before they become overtired."
)
ROUTINE = (
    "A calm routine before the nap helps: close the curtains, read a short book and use the same words "
    "every day. Keep the room quiet, dark and cool."
)
SCREEN = (
    "Children under two should not use screens, apart from video calls with family. From two to five "
    "years, keep screen time under one hour a day and watch together."
)

NAPS = {
    "source_app": "parenting",
    "source_id": "demo-naps",
    "source": "post",
    "title": "Daytime naps for toddlers",
    "language": "en",
    "category": "parenting",
    "published_at": "2026-12-01T09:00:00Z",
}
SCREENS = {**NAPS, "source_id": "demo-screens", "title": "Screen time for young children"}
TEXT_URL = "/api/ingest/documents/text"

Ask = Callable[[str], Awaitable[dict]]


def naps_v1() -> str:
    return "\n\n".join([INTRO, NAP_V1, SIGNS, ROUTINE])


def naps_v2() -> str:
    return "\n\n".join([INTRO, NAP_V2, SIGNS, ROUTINE])


@contextmanager
def local_knowledge_base(writer: FakeKnowledgeWriter) -> Iterator[None]:
    """The chat's Knowledge Base search reads the fake writer (same code path as Bedrock from Retrieve's
    response on: _to_passage, the score filter or the reranker). Settings are restored afterwards."""
    settings = get_settings()
    saved = (settings.knowledge_provider, settings.ingest_chunk_max_chars, kb._bedrock_search_async)

    async def search(query: str, collection: str, k: int, age_group: str | None = None) -> list:
        results = writer.retrieve(query, collection, k, age_group)
        return [kb._to_passage(r, i, collection) for i, r in enumerate(results)]

    settings.knowledge_provider = "bedrock"
    settings.ingest_chunk_max_chars = DEMO_CHUNK_MAX_CHARS
    kb._bedrock_search_async = search
    try:
        yield
    finally:
        settings.knowledge_provider, settings.ingest_chunk_max_chars, kb._bedrock_search_async = saved


async def run_worker(sessions: async_sessionmaker[AsyncSession], storage, writer) -> dict[str, int]:
    """Worker passes until nothing moves (as the background worker would). Returns the summed counts."""
    total = {"chunked": 0, "removed": 0, "uploaded": 0, "finished": 0}
    for _ in range(10):
        moved = await worker.run_once(sessions, storage, writer)
        if not any(moved.values()):
            break
        for key, value in moved.items():
            total[key] += value
    return total


async def snapshot(sessions: async_sessionmaker[AsyncSession], writer: FakeKnowledgeWriter) -> dict[str, Any]:
    """What is stored and searchable right now."""
    async with sessions() as s:
        documents = await s.scalar(select(func.count()).select_from(Document))
        chunks = await s.scalar(select(func.count()).select_from(DocumentChunk))
        pending = await s.scalar(select(func.count()).select_from(KbDeletion))
        naps = (await s.execute(select(Document).where(Document.source_id == "demo-naps"))).scalar_one()
    searchable = [writer.objects[uri.removeprefix(writer.uri(""))].decode() for uri in writer.indexed]
    return {
        "documents": documents,
        "chunk_rows": chunks,
        "kb_chunks": len(writer.indexed),
        "kb_files": len(writer.objects),  # chunk files + their .metadata.json
        "embedded_total": len(writer.ingested),  # every chunk ever sent to be embedded
        "pending_removals": pending,
        "naps_version": naps.version,
        "naps_status": naps.status,
        "old_fact_searchable": any(OLD_FACT in t for t in searchable),
        "new_fact_searchable": any(NEW_FACT in t for t in searchable),
    }


def answer_summary(final: dict) -> dict[str, Any]:
    passages = final.get("passages") or []
    return {
        "status": final.get("status"),
        "answer": (final.get("answer") or "").strip(),
        "citations": [c.get("sourceTitle") or "?" for c in final.get("citations") or []],
        "top_passages": [p.get("text", "").split("\n\n", 1)[-1][:160] for p in passages[:2]],
        "old_fact_in_answer": OLD_FACT in (final.get("answer") or ""),
        "new_fact_in_answer": NEW_FACT in (final.get("answer") or ""),
        "old_fact_in_passages": any(OLD_FACT in p.get("text", "") for p in passages),
        "new_fact_in_passages": any(NEW_FACT in p.get("text", "") for p in passages),
    }


async def send(client: AsyncClient, metadata: dict, content: str, method: str = "POST") -> dict:
    res = await client.request(
        method, TEXT_URL, json={"metadata": metadata, "content": content, "format": "markdown"}
    )
    if res.status_code not in (200, 202):
        raise RuntimeError(f"{method} {metadata['source_id']}: {res.status_code} {res.text}")
    return {"http": res.status_code, **res.json()}


async def run_demo(
    client: AsyncClient,
    sessions: async_sessionmaker[AsyncSession],
    storage: LocalStorage,
    writer: FakeKnowledgeWriter,
    ask: Ask,
) -> list[dict[str, Any]]:
    """The demo steps. Each step: what was done, the API answers, the worker counts, the state after it and,
    for the questions, the answer. Call it inside local_knowledge_base(writer)."""
    steps: list[dict[str, Any]] = []

    async def step(name: str, sent: list[dict] | None = None, asked: dict | None = None) -> None:
        moved = await run_worker(sessions, storage, writer)
        steps.append(
            {
                "step": name,
                "api": sent or [],
                "worker": moved,
                "state": await snapshot(sessions, writer),
                **({"answer": answer_summary(asked)} if asked is not None else {}),
            }
        )

    await step(
        "1. Add two documents (naps v1, screen time)",
        [await send(client, NAPS, naps_v1()), await send(client, SCREENS, SCREEN)],
    )
    await step("2. Ask the question", asked=await ask(QUESTION))
    await step(
        "3. Send naps v1 again, twice (a retry)",
        [await send(client, NAPS, naps_v1()), await send(client, NAPS, naps_v1())],
    )
    await step(
        "4. Replace naps with v2 (PUT, one paragraph changed)", [await send(client, NAPS, naps_v2(), "PUT")]
    )
    await step("5. Ask the same question again", asked=await ask(QUESTION))
    await step("6. Send v2 again with PUT (a retry)", [await send(client, NAPS, naps_v2(), "PUT")])
    return steps


def report(steps: list[dict[str, Any]], mode: str) -> str:
    lines = [
        f"# Document update demo ({datetime.now():%Y-%m-%d %H:%M})",
        "",
        f"- mode: {mode}",
        "- real: ingestion API, worker, chat graph",
        "- stand-in: the Knowledge Base (in memory, word-overlap search instead of vectors)",
        f"- chunk size {DEMO_CHUNK_MAX_CHARS} characters (each paragraph is one chunk)",
        f"- question: {QUESTION!r}; old fact {OLD_FACT!r} (v1), new fact {NEW_FACT!r} (v2)",
        "",
        "| Step | API | Worker (chunked / removed / uploaded / finished) | Rows: documents / chunks "
        "| Knowledge Base chunks | Sent to embed (total) | Version | Old fact searchable "
        "| New fact searchable |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for s in steps:
        api = ", ".join(f"{a['http']} {a['result']}" for a in s["api"]) or "–"
        w, st = s["worker"], s["state"]
        lines.append(
            f"| {s['step']} | {api} | {w['chunked']} / {w['removed']} / {w['uploaded']} / {w['finished']} | "
            f"{st['documents']} / {st['chunk_rows']} | {st['kb_chunks']} | {st['embedded_total']} | "
            f"{st['naps_version']} | {'yes' if st['old_fact_searchable'] else 'no'} | "
            f"{'yes' if st['new_fact_searchable'] else 'no'} |"
        )
    for s in steps:
        if "answer" not in s:
            continue
        a = s["answer"]
        lines += [
            "",
            f"## {s['step']}",
            "",
            f"status `{a['status']}`, citations: {', '.join(a['citations']) or '–'}",
            "",
            "> " + a["answer"].replace("\n", "\n> "),
            "",
            f"- {OLD_FACT} in the answer: {a['old_fact_in_answer']}, "
            f"in the passages: {a['old_fact_in_passages']}",
            f"- {NEW_FACT} in the answer: {a['new_fact_in_answer']}, "
            f"in the passages: {a['new_fact_in_passages']}",
            f"- top passage: {a['top_passages'][0] if a['top_passages'] else '–'}",
        ]
    return "\n".join(lines) + "\n"


async def main(fake: bool) -> Path:
    from httpx import ASGITransport
    from sqlalchemy.pool import StaticPool

    from app.chat.ai.graph import graph
    from app.core.db import create_engine, get_async_session, get_session_maker
    from app.ingestion.storage import get_storage
    from app.main import app
    from app.models import Base

    engine = create_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def one_session():
        async with sessions() as session:
            yield session

    async def ask(question: str) -> dict:
        return await graph.ainvoke({"question": question, "language": "en", "history": []})

    with tempfile.TemporaryDirectory(prefix="demo-ingest-") as tmp:
        storage = LocalStorage(Path(tmp))
        app.dependency_overrides[get_async_session] = one_session
        app.dependency_overrides[get_session_maker] = lambda: sessions
        app.dependency_overrides[get_storage] = lambda: storage
        writer = FakeKnowledgeWriter()
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://demo") as client:
                with local_knowledge_base(writer):
                    steps = await run_demo(client, sessions, storage, writer, ask)
        finally:
            app.dependency_overrides.clear()
            await engine.dispose()

    settings = get_settings()
    mode = (
        "--fake (no AWS; canned answer)"
        if fake
        else f"models from backend/.env (LLM {settings.llm_provider} {settings.bedrock_model_id or ''}, "
        f"router {settings.router_provider}, rerank {settings.rerank_provider})"
    )
    text = report(steps, mode)
    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / f"{datetime.now():%Y-%m-%d_%H%M}_document-update-demo.md"
    out.write_text(text, encoding="utf-8")
    print(text)  # noqa: T201
    print(f"written to {out}")  # noqa: T201
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--fake", action="store_true", help="fake models: no AWS at all")
    asyncio.run(main(parser.parse_args().fake))
