"""Automatic labels (app/knowledge/labels.py), their way into the Knowledge Base metadata, corrections via
PATCH, and the age filter in search (RETRIEVE_AGE_FILTER). Fake writer / stubs only, no AWS."""

import json
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.chat.ai.knowledge import kb
from app.chat.ai.nodes.retrieve import retrieve
from app.core.settings import get_settings
from app.ingestion.pipeline import worker
from app.ingestion.pipeline.kb_writer import FakeKnowledgeWriter
from app.ingestion.storage import LocalStorage
from app.knowledge.labels import (
    age_groups_in,
    chunk_age_group,
    document_labels,
    effective_labels,
    topics_in,
)
from tests.test_ingestion_pipeline import add_post, chunks_of, small_chunks
from tests.test_ingestion_updates import DOC_URL

__all__ = ["small_chunks"]

# each longer than half a 300-character chunk, so every paragraph is its own chunk (small_chunks)
TODDLER = (
    "How long and when: a 2-year-old usually needs one daytime nap of about two hours after lunch. "
    "Let the child wake up on their own and keep the afternoon quiet."
)
TEEN = (
    "Teenagers often go to sleep late and find it hard to get up for the first lesson. Agree on a time "
    "when phones leave the bedroom, also at weekends."
)
GENERAL = (
    "A calm, predictable bedtime routine helps every child fall asleep: a bath, a short book and lights "
    "out at about the same time, with the same words every evening."
)


# ---------- rules ----------


@pytest.mark.parametrize(
    ("text", "groups"),
    [
        ("a 2-year-old needs one nap", {"toddler"}),
        ("my 6 months old baby", {"baby"}),
        ("Ինչպե՞ս սովորեցնել 2 տարեկանին ինքնուրույն քնել", {"toddler"}),
        ("8 ամսական երեխան", {"baby"}),
        ("դեռահասների համար", {"teen"}),
        ("in kindergarten and preschool", {"preschool"}),
        ("from 4 to 10 years old", {"school"}),  # only the number right before "years old" counts
        ("a newborn and a teenager", {"baby", "teen"}),
        ("every child needs routines", set()),
        ("the teacher said", set()),  # "teen" only at the start of a word
    ],
)
def test_age_groups_in(text: str, groups: set[str]) -> None:
    assert age_groups_in(text) == groups


def test_chunk_age_group_is_conservative() -> None:
    assert chunk_age_group(TODDLER, "all") == "toddler"
    assert chunk_age_group(GENERAL, "toddler") == "toddler"  # names none: the document's
    assert chunk_age_group(GENERAL, "all") == "all"
    assert chunk_age_group("a newborn and a teenager", "toddler") == "all"  # two groups: no single one


def test_topics_need_two_hits_and_at_most_three() -> None:
    assert topics_in("sleep and nap; a short book") == ["sleep"]
    assert topics_in("one mention of sleep") == []
    text = "sleep nap bedtime; screen tablet phone; homework school; fever doctor"
    assert topics_in(text) == ["screens", "sleep", "health"]  # most hits first, then by name
    assert document_labels("Քնի ռեժիմ", "Երեխան պետք է քնի։ 2 տարեկան") == {
        "age_group": "toddler",
        "topics": ["sleep"],
    }


def test_corrections_win() -> None:
    auto = {"age_group": "toddler", "topics": ["sleep"]}
    assert effective_labels(auto, None) == auto
    assert effective_labels(auto, {"age_group": "preschool"}) == {
        "age_group": "preschool",
        "topics": ["sleep"],
    }
    assert effective_labels(None, None) == {"age_group": "all", "topics": []}


# ---------- pipeline and API ----------


async def test_chunks_are_labelled_and_the_labels_reach_the_knowledge_base(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks
) -> None:
    doc_id = await add_post(ingest, content="\n\n".join([TODDLER, TEEN, GENERAL]), title="Sleep at every age")
    writer = FakeKnowledgeWriter()
    await worker.run_once(session_maker, LocalStorage(storage_dir), writer)

    chunks = await chunks_of(session_maker, doc_id)
    assert [c.age_group for c in chunks] == ["toddler", "teen", "all"]  # the document names two groups
    for chunk in chunks:
        attributes = json.loads(writer.objects[f"{chunk.s3_key}.metadata.json"])["metadataAttributes"]
        assert attributes["age_group"] == chunk.age_group
        assert attributes["topics"] == "sleep"

    body = (await ingest.get(DOC_URL)).json()
    assert body["labels"] == {"age_group": "all", "topics": ["sleep"]}
    assert body["label_overrides"] is None
    assert [c["age_group"] for c in (await ingest.get(f"{DOC_URL}/chunks")).json()["chunks"]] == [
        "toddler",
        "teen",
        "all",
    ]


async def test_a_label_correction_relabels_the_chunks_without_new_keys(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks
) -> None:
    doc_id = await add_post(ingest, content="\n\n".join([TODDLER, GENERAL]))
    writer, storage = FakeKnowledgeWriter(), LocalStorage(storage_dir)
    await worker.run_once(session_maker, storage, writer)
    keys = [c.s3_key for c in await chunks_of(session_maker, doc_id)]

    res = await ingest.patch(
        DOC_URL, json={"labels": {"age_group": "preschool", "topics": ["sleep", "family"]}}
    )
    assert (res.status_code, res.json()["result"]) == (202, "updated")
    await worker.run_once(session_maker, storage, writer)
    chunks = await chunks_of(session_maker, doc_id)
    assert [c.age_group for c in chunks] == ["preschool", "preschool"]
    assert [c.s3_key for c in chunks] == keys  # same text: same files, only the metadata changed
    assert writer.deleted == []
    attributes = json.loads(writer.objects[f"{keys[0]}.metadata.json"])["metadataAttributes"]
    assert (attributes["age_group"], attributes["topics"]) == ("preschool", "sleep,family")
    body = (await ingest.get(DOC_URL)).json()
    assert body["label_overrides"] == {"age_group": "preschool", "topics": ["sleep", "family"]}

    # the same correction again changes nothing; null takes a correction back
    assert (await ingest.patch(DOC_URL, json={"labels": {"age_group": "preschool"}})).json()[
        "result"
    ] == "unchanged"
    assert (await ingest.patch(DOC_URL, json={"labels": {"age_group": None}})).json()["result"] == "updated"
    await worker.run_once(session_maker, storage, writer)
    assert [c.age_group for c in await chunks_of(session_maker, doc_id)] == ["toddler", "toddler"]
    assert (await ingest.get(DOC_URL)).json()["label_overrides"] == {"topics": ["sleep", "family"]}


@pytest.mark.parametrize(
    ("labels", "loc"),
    [
        ({"age_group": "adult"}, ["body", "labels", "age_group"]),
        ({"topics": ["cooking"]}, ["body", "labels", "topics"]),
        ({"topics": ["sleep", "health", "family", "school"]}, ["body", "labels", "topics"]),
        ({"colour": "red"}, ["body", "labels", "colour"]),
    ],
)
async def test_invalid_label_correction_is_422(ingest: AsyncClient, labels: dict, loc: list) -> None:
    await add_post(ingest)
    res = await ingest.patch(DOC_URL, json={"labels": labels})
    assert res.status_code == 422, res.text
    assert loc in [e["loc"] for e in res.json()["detail"]]


# ---------- the age filter in search ----------


def test_retrieve_filter() -> None:
    assert kb.retrieve_filter("parenting") == {"equals": {"key": "collection", "value": "parenting"}}
    assert kb.retrieve_filter("parenting", "toddler") == {
        "andAll": [
            {"equals": {"key": "collection", "value": "parenting"}},
            {"in": {"key": "age_group", "value": ["toddler", "all"]}},
        ]
    }


@pytest.fixture
def labelled_kb(monkeypatch: pytest.MonkeyPatch) -> FakeKnowledgeWriter:
    """The chat's Bedrock search path, reading a fake Knowledge Base with three labelled chunks."""
    import asyncio

    writer = FakeKnowledgeWriter()
    for key, text, age in (("t.md", TODDLER, "toddler"), ("n.md", TEEN, "teen"), ("g.md", GENERAL, "all")):
        asyncio.run(writer.put_chunk(key, text, {"collection": "parenting", "title": key, "age_group": age}))
    asyncio.run(writer.ingest([writer.uri(k) for k in ("t.md", "n.md", "g.md")]))
    calls: list = []

    def search(question: str, collection: str, k: int, age_group: str | None = None) -> list:
        calls.append(age_group)
        results = writer.retrieve(question, collection, k, age_group)
        return [kb._to_passage(r, i, collection) for i, r in enumerate(results)]

    settings = get_settings()
    monkeypatch.setattr(settings, "knowledge_provider", "bedrock")
    monkeypatch.setattr(settings, "retrieve_min_score", 0.0)
    monkeypatch.setattr(kb, "_bedrock_search", search)
    writer.calls = calls  # type: ignore[attr-defined]
    return writer


async def test_search_with_an_age_group_leaves_out_other_ages(labelled_kb) -> None:
    result = await kb.search_kb("sleep nap bedtime", "parenting", 5, age_group="toddler")
    assert sorted(p["source_title"] for p in result.passages) == ["g.md", "t.md"]
    assert (result.age_filter, result.age_filter_relaxed) == ("toddler", False)
    unfiltered = await kb.search_kb("sleep nap bedtime", "parenting", 5)
    assert len(unfiltered.passages) == 3 and unfiltered.age_filter is None


async def test_nothing_with_the_filter_searches_again_without_it(labelled_kb) -> None:
    labelled_kb.indexed.discard(labelled_kb.uri("g.md"))
    labelled_kb.indexed.discard(labelled_kb.uri("t.md"))
    result = await kb.search_kb("sleep", "parenting", 5, age_group="baby")
    assert [p["source_title"] for p in result.passages] == ["n.md"]
    assert result.age_filter_relaxed is True
    assert labelled_kb.calls == ["baby", None]


async def test_retrieve_node_uses_the_childs_age_group_only_when_enabled(labelled_kb, monkeypatch) -> None:
    state = {
        "question": "sleep",
        "collection": "parenting",
        "analysis": {"age_group": "teen", "search_query": "sleep"},
    }
    off = await retrieve(state)
    assert "retrieval_filter" not in off and len(off["passages"]) == 3

    monkeypatch.setattr(get_settings(), "retrieve_age_filter", True)
    on = await retrieve(state)
    assert on["retrieval_filter"] == {"age_group": "teen", "relaxed": False}
    assert sorted(p["source_title"] for p in on["passages"]) == ["g.md", "n.md"]
    no_age = await retrieve({**state, "analysis": {"search_query": "sleep"}})
    assert "retrieval_filter" not in no_age


def test_the_trace_records_the_filter() -> None:
    from app.observability.tracer import summarize_node

    assert summarize_node({"retrieval_filter": {"age_group": "teen", "relaxed": True}})[
        "retrieval_filter"
    ] == {
        "age_group": "teen",
        "relaxed": True,
    }
