"""eval/demo_document_update.py, offline (fake models, the fake Knowledge Base): replacing a document changes
what the chat retrieves, and sending a document again creates no duplicates."""

import importlib.util
import sys
from pathlib import Path

from httpx import AsyncClient

from app.chat.ai.graph import graph
from app.ingestion.pipeline.kb_writer import FakeKnowledgeWriter
from app.ingestion.storage import LocalStorage

EVAL_DIR = Path(__file__).resolve().parent.parent / "eval"
_spec = importlib.util.spec_from_file_location("demo_document_update", EVAL_DIR / "demo_document_update.py")
demo = importlib.util.module_from_spec(_spec)
sys.modules["demo_document_update"] = demo
_spec.loader.exec_module(demo)


async def ask(question: str) -> dict:
    return await graph.ainvoke({"question": question, "language": "en", "history": []})


async def test_replacing_a_document_changes_the_answer_without_duplicates(
    ingest: AsyncClient, storage_dir: Path, session_maker
) -> None:
    writer = FakeKnowledgeWriter()
    with demo.local_knowledge_base(writer):
        steps = await demo.run_demo(ingest, session_maker, LocalStorage(storage_dir), writer, ask)
    added, asked_v1, resent, replaced, asked_v2, resent_v2 = steps

    # 1. naps (4 paragraphs = 4 chunks) + screen time (1 chunk), all searchable
    assert [a["result"] for a in added["api"]] == ["created", "created"]
    assert (added["state"]["chunk_rows"], added["state"]["kb_chunks"], added["state"]["embedded_total"]) == (
        5,
        5,
        5,
    )

    # 2. the answer is built from v1
    assert asked_v1["answer"]["status"] == "answered"
    assert asked_v1["answer"]["old_fact_in_passages"] and not asked_v1["answer"]["new_fact_in_passages"]
    assert demo.OLD_FACT in asked_v1["answer"]["top_passages"][0]

    # 3. sending it again: unchanged, nothing processed, no duplicates
    assert [(a["http"], a["result"]) for a in resent["api"]] == [(200, "unchanged"), (200, "unchanged")]
    assert resent["worker"] == {"chunked": 0, "removed": 0, "uploaded": 0, "finished": 0}
    assert resent["state"] == asked_v1["state"]

    # 4. replace: one chunk embedded, one removed, three reused; still 5 chunks; the old text is gone
    assert [(a["http"], a["result"], a["version"]) for a in replaced["api"]] == [(202, "replaced", 2)]
    assert replaced["worker"] == {"chunked": 1, "removed": 1, "uploaded": 1, "finished": 1}
    state = replaced["state"]
    assert (state["documents"], state["chunk_rows"], state["kb_chunks"]) == (2, 5, 5)
    assert state["embedded_total"] == 6  # 5 + the one changed paragraph
    assert state["pending_removals"] == 0
    assert (state["old_fact_searchable"], state["new_fact_searchable"]) == (False, True)

    # 5. the same question now retrieves v2 only
    assert asked_v2["answer"]["new_fact_in_passages"] and not asked_v2["answer"]["old_fact_in_passages"]
    assert demo.NEW_FACT in asked_v2["answer"]["top_passages"][0]

    # 6. PUT of the same v2 again: unchanged
    assert [(a["http"], a["result"]) for a in resent_v2["api"]] == [(200, "unchanged")]
    assert resent_v2["state"] == asked_v2["state"]

    report = demo.report(steps, "test")
    assert "| 4. Replace naps with v2" in report and "202 replaced" in report


def test_the_fake_retrieve_filters_by_collection_and_scores_by_overlap() -> None:
    import asyncio

    writer = FakeKnowledgeWriter()
    asyncio.run(writer.put_chunk("a.md", "daytime nap two hours", {"collection": "parenting", "title": "A"}))
    asyncio.run(writer.put_chunk("b.md", "homework every day", {"collection": "school", "title": "B"}))
    asyncio.run(writer.put_chunk("c.md", "bedtime routine", {"collection": "parenting", "title": "C"}))
    asyncio.run(writer.ingest([writer.uri("a.md"), writer.uri("b.md"), writer.uri("c.md")]))
    results = writer.retrieve("how long is a daytime nap", "parenting", 5)
    assert [r["metadata"]["title"] for r in results] == ["A", "C"]  # never the school chunk
    assert results[0]["score"] > results[1]["score"] == 0.0
    assert results[0]["location"]["s3Location"]["uri"] == "s3://fake-bucket/a.md"
