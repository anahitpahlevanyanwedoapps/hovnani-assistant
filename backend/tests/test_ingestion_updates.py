"""Document updates in the pipeline: unchanged chunks are not uploaded (embedded) again, changed ones are,
and chunks that are gone leave the Knowledge Base (kb_deletions -> remove_obsolete). Fake writer, no AWS."""

import json
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.settings import get_settings
from app.ingestion.api import service
from app.ingestion.models import Document, KbDeletion
from app.ingestion.pipeline import worker
from app.ingestion.pipeline.enrich import DocumentInfo
from app.ingestion.pipeline.kb_writer import FakeKnowledgeWriter, WriterError
from app.ingestion.storage import LocalStorage
from tests.ingestion_files import make_docx, make_pdf
from tests.test_ingestion_pipeline import (
    FILE_URL,
    TEXT_URL,
    WORDS,
    add_book,
    add_post,
    book_meta,
    chunks_of,
    prose,
    small_chunks,
    status_of,
)

__all__ = ["small_chunks"]  # the fixture, imported so pytest finds it here

ALL_PASS = {"chunked": 1, "removed": 0, "uploaded": 1, "finished": 1}


def paragraph(i: int) -> str:
    """~190 characters, different for every i: with 300-character chunks every paragraph is its own chunk."""
    words = WORDS[i % len(WORDS) :] + WORDS[: i % len(WORDS)]
    return f"Paragraph {i}. " + " ".join(words) + ", " + " ".join(reversed(words)) + "."


def post_text(*numbers: int) -> str:
    return "\n\n".join(paragraph(i) for i in numbers)


async def replace_stored_text(
    sessions: async_sessionmaker[AsyncSession], storage_dir: Path, doc_id: str, text: str
) -> None:
    """Stand-in for a replaced upload: new stored content, document back to "received"."""
    (storage_dir / doc_id / "original.md").write_text(text + "\n", encoding="utf-8")
    assert await worker.reprocess(sessions, doc_id)


async def pending_deletions(sessions: async_sessionmaker[AsyncSession]) -> list[KbDeletion]:
    async with sessions() as s:
        return list((await s.execute(select(KbDeletion).order_by(KbDeletion.s3_key))).scalars())


async def indexed_keys(sessions, writer: FakeKnowledgeWriter, doc_id: str) -> tuple[set[str], set[str]]:
    """(the chunk keys of the document, the keys the fake Knowledge Base has indexed for it)."""
    ours = {c.s3_key for c in await chunks_of(sessions, doc_id)}
    in_kb = {uri.removeprefix(writer.uri("")) for uri in writer.indexed if f"/{doc_id}/" in uri}
    return ours, in_kb


async def test_reprocessing_an_unchanged_document_uploads_nothing(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks
) -> None:
    doc_id = await add_book(ingest)
    writer, storage = FakeKnowledgeWriter(), LocalStorage(storage_dir)
    assert await worker.run_once(session_maker, storage, writer) == ALL_PASS
    first = await chunks_of(session_maker, doc_id)
    embedded = len(writer.ingested)
    assert embedded == len(first) >= 4

    assert await worker.reprocess(session_maker, doc_id)
    assert await worker.run_once(session_maker, storage, writer) == ALL_PASS
    assert await status_of(session_maker, doc_id) == ("ready", None)
    again = await chunks_of(session_maker, doc_id)
    assert [(c.s3_key, c.kb_hash) for c in again] == [(c.s3_key, c.kb_hash) for c in first]
    assert len(writer.ingested) == embedded  # nothing sent to be embedded again
    assert writer.deleted == []
    ours, in_kb = await indexed_keys(session_maker, writer, doc_id)
    assert ours == in_kb


async def test_replacing_one_paragraph_reembeds_only_that_chunk(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks
) -> None:
    doc_id = await add_post(ingest, content=post_text(0, 1, 2, 3))
    writer, storage = FakeKnowledgeWriter(), LocalStorage(storage_dir)
    await worker.run_once(session_maker, storage, writer)
    before = {c.s3_key for c in await chunks_of(session_maker, doc_id)}
    assert len(before) == 4
    embedded = len(writer.ingested)

    await replace_stored_text(session_maker, storage_dir, doc_id, post_text(0, 1, 9, 3))  # paragraph 2 -> 9
    assert await worker.run_once(session_maker, storage, writer) == {
        "chunked": 1,
        "removed": 1,  # the old paragraph 2, before anything new is uploaded
        "uploaded": 1,
        "finished": 1,
    }
    after = {c.s3_key for c in await chunks_of(session_maker, doc_id)}
    (new_key,) = after - before
    (old_key,) = before - after
    assert writer.ingested[embedded:] == [writer.uri(new_key)]  # one chunk embedded, three reused
    assert writer.deleted == [old_key]
    assert old_key not in writer.objects and f"{old_key}.metadata.json" not in writer.objects
    ours, in_kb = await indexed_keys(session_maker, writer, doc_id)
    assert ours == in_kb  # no obsolete text left, no duplicates
    assert await pending_deletions(session_maker) == []
    assert await status_of(session_maker, doc_id) == ("ready", None)


async def test_a_title_change_reembeds_everything_and_removes_the_old_chunks(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks
) -> None:
    """The title is in every chunk's context header, so every chunk's embedding input changes."""
    doc_id = await add_post(ingest, content=post_text(0, 1, 2))
    writer, storage = FakeKnowledgeWriter(), LocalStorage(storage_dir)
    await worker.run_once(session_maker, storage, writer)
    before = {c.s3_key for c in await chunks_of(session_maker, doc_id)}

    async with session_maker() as s:
        await s.execute(update(Document).where(Document.document_id == doc_id).values(title="Նոր վերնագիր"))
        await s.commit()
    assert await worker.reprocess(session_maker, doc_id)
    await worker.run_once(session_maker, storage, writer)

    chunks = await chunks_of(session_maker, doc_id)
    assert all(c.text.startswith("Գրառում: Նոր վերնագիր") for c in chunks)
    assert {c.s3_key for c in chunks}.isdisjoint(before)
    assert sorted(writer.deleted) == sorted(before)
    ours, in_kb = await indexed_keys(session_maker, writer, doc_id)
    assert ours == in_kb and len(ours) == 3


async def test_a_category_change_moves_the_chunks_without_reembedding_their_text(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks
) -> None:
    doc_id = await add_post(ingest, content=post_text(0, 1, 2))
    writer, storage = FakeKnowledgeWriter(), LocalStorage(storage_dir)
    await worker.run_once(session_maker, storage, writer)
    before = {c.s3_key for c in await chunks_of(session_maker, doc_id)}
    assert all(k.startswith("chunks/parenting/") for k in before)

    async with session_maker() as s:
        await s.execute(update(Document).where(Document.document_id == doc_id).values(category="school"))
        await s.commit()
    assert await worker.reprocess(session_maker, doc_id)
    first = await worker.run_once(session_maker, storage, writer)
    assert (first["chunked"], first["uploaded"]) == (1, 1)
    # the old keys are queued while uploading, and removed on the next pass
    assert len(await pending_deletions(session_maker)) == 3
    assert (await worker.run_once(session_maker, storage, writer))["removed"] == 3

    after = {c.s3_key for c in await chunks_of(session_maker, doc_id)}
    assert all(k.startswith("chunks/school/") for k in after)
    assert {k.rsplit("/", 1)[1] for k in after} == {k.rsplit("/", 1)[1] for k in before}  # same text hashes
    assert sorted(writer.deleted) == sorted(before)
    ours, in_kb = await indexed_keys(session_maker, writer, doc_id)
    assert ours == in_kb
    assert await pending_deletions(session_maker) == []


class FlakyDeleteWriter(FakeKnowledgeWriter):
    def __init__(self) -> None:
        super().__init__()
        self.delete_error: WriterError | None = None

    async def delete(self, keys: list[str]) -> None:
        if self.delete_error:
            raise self.delete_error
        await super().delete(keys)


async def test_a_failed_removal_is_retried(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks
) -> None:
    doc_id = await add_post(ingest, content=post_text(0, 1))
    writer, storage = FlakyDeleteWriter(), LocalStorage(storage_dir)
    await worker.run_once(session_maker, storage, writer)
    await replace_stored_text(session_maker, storage_dir, doc_id, post_text(0, 5))

    writer.delete_error = WriterError("ThrottlingException", "slow down")
    assert (await worker.run_once(session_maker, storage, writer))["removed"] == 0
    (pending,) = await pending_deletions(session_maker)
    assert pending.attempts == 1 and pending.error.startswith("ThrottlingException")
    assert writer.uri(pending.s3_key) in writer.indexed  # still searchable until the removal works

    writer.delete_error = None
    assert (await worker.run_once(session_maker, storage, writer))["removed"] == 1
    assert await pending_deletions(session_maker) == []
    ours, in_kb = await indexed_keys(session_maker, writer, doc_id)
    assert ours == in_kb


async def test_a_removal_that_keeps_failing_is_left_for_review(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks, monkeypatch
) -> None:
    monkeypatch.setattr(worker, "MAX_DELETE_ATTEMPTS", 2)
    doc_id = await add_post(ingest, content=post_text(0, 1))
    writer, storage = FlakyDeleteWriter(), LocalStorage(storage_dir)
    await worker.run_once(session_maker, storage, writer)
    await replace_stored_text(session_maker, storage_dir, doc_id, post_text(0, 5))
    writer.delete_error = WriterError("AccessDenied", "no bedrock:DeleteKnowledgeBaseDocuments")
    for _ in range(4):
        await worker.run_once(session_maker, storage, writer)
    (pending,) = await pending_deletions(session_maker)
    assert pending.attempts == 2 and pending.error.startswith("AccessDenied")


async def test_text_that_comes_back_before_its_removal_is_kept(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks
) -> None:
    """v1 -> v2 (removing v1's chunk fails) -> v1 again: the chunk is in use again and must not be deleted."""
    doc_id = await add_post(ingest, content=post_text(0, 1))
    writer, storage = FlakyDeleteWriter(), LocalStorage(storage_dir)
    await worker.run_once(session_maker, storage, writer)
    v1 = {c.s3_key for c in await chunks_of(session_maker, doc_id)}

    writer.delete_error = WriterError("ThrottlingException", "slow down")
    await replace_stored_text(session_maker, storage_dir, doc_id, post_text(0, 5))
    await worker.run_once(session_maker, storage, writer)
    await replace_stored_text(session_maker, storage_dir, doc_id, post_text(0, 1))
    writer.delete_error = None
    await worker.run_once(session_maker, storage, writer)
    await worker.run_once(session_maker, storage, writer)

    ours, in_kb = await indexed_keys(session_maker, writer, doc_id)
    assert ours == in_kb == v1
    assert await pending_deletions(session_maker) == []


async def test_a_deleted_document_row_does_not_stop_the_removal(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks
) -> None:
    """kb_deletions has no foreign key: queued keys are removed even after the document row is gone."""
    from app.ingestion.kb_deletions import queue_kb_deletions

    doc_id = await add_post(ingest, content=post_text(0, 1))
    writer, storage = FakeKnowledgeWriter(), LocalStorage(storage_dir)
    await worker.run_once(session_maker, storage, writer)
    keys = [c.s3_key for c in await chunks_of(session_maker, doc_id)]
    async with session_maker() as s:
        assert await queue_kb_deletions(s, doc_id, [*keys, keys[0], None]) == 2
        doc = (await s.execute(select(Document).where(Document.document_id == doc_id))).scalar_one()
        await s.delete(doc)
        await s.commit()
    assert (await worker.run_once(session_maker, storage, writer))["removed"] == 2
    assert writer.indexed == set()


def test_the_same_chunk_text_twice_is_stored_once(tmp_path: Path) -> None:
    (tmp_path / "doc").mkdir()
    path = tmp_path / "doc" / "original.md"
    path.write_text(post_text(0, 1, 0, 2) + "\n", encoding="utf-8")
    doc = DocumentInfo(
        pk=None,
        document_id="doc",
        source_app="parenting",
        source_id="doc",
        source="post",
        title="T",
        language="en",
        category="parenting",
        meta={},
        file_type="md",
        file_path="doc/original.md",
    )
    settings = get_settings().model_copy(
        update={"ingest_chunk_max_chars": 300, "ingest_chunk_overlap_chars": 40}
    )
    rows, _ = worker.build_chunks(path, doc, settings)
    assert len(rows) == 3
    assert [r.chunk_index for r in rows] == [0, 1, 2]
    assert len({r.content_hash for r in rows}) == 3


async def test_version_starts_at_one(ingest: AsyncClient, session_maker) -> None:
    doc_id = await add_post(ingest)
    async with session_maker() as s:
        version = await s.scalar(select(func.max(Document.version)).where(Document.document_id == doc_id))
    assert version == 1


# ---------- the API: repeated uploads, replace, metadata, delete, archive ----------

POST_META = {
    "source_app": "parenting",
    "source_id": "post-1",
    "source": "post",
    "title": "Քնի մասին",
    "language": "hy",
    "category": "parenting",
    "published_at": "2026-11-30T10:00:00Z",
}
DOC_URL = "/api/ingest/documents/parenting/post-1"


async def send_post(client: AsyncClient, content: str, method: str = "POST", **meta):
    body = {"metadata": {**POST_META, **meta}, "content": content, "format": "markdown"}
    return await client.request(method, TEXT_URL, json=body)


async def send_book(client: AsyncClient, data: bytes, filename: str, method: str = "POST", **meta):
    return await client.request(
        method, FILE_URL, data={"metadata": json.dumps(book_meta(**meta))}, files={"file": (filename, data)}
    )


async def processed_post(client: AsyncClient, sessions, storage_dir: Path, content: str):
    """A post sent and taken all the way to "ready" with a fake Knowledge Base."""
    writer = FakeKnowledgeWriter()
    assert (await send_post(client, content)).status_code == 202
    await worker.run_once(sessions, LocalStorage(storage_dir), writer)
    assert await status_of(sessions, "parenting-post-1") == ("ready", None)
    return writer


async def set_status(sessions, value: str) -> None:
    async with sessions() as s:
        await s.execute(update(Document).values(status=value))
        await s.commit()


async def test_sending_the_same_document_again_is_unchanged(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks
) -> None:
    writer = await processed_post(ingest, session_maker, storage_dir, post_text(0, 1))
    embedded = len(writer.ingested)
    for _ in range(3):
        res = await send_post(ingest, post_text(0, 1))
        assert res.status_code == 200
        assert res.json() == {
            "document_id": "parenting-post-1",
            "status": "ready",
            "version": 1,
            "result": "unchanged",
        }
    await worker.run_once(session_maker, LocalStorage(storage_dir), writer)
    async with session_maker() as s:
        assert await s.scalar(select(func.count()).select_from(Document)) == 1
    assert len(writer.ingested) == embedded
    assert len(await chunks_of(session_maker, "parenting-post-1")) == 2

    # the same source_id with other content or metadata is still a conflict on POST
    assert (await send_post(ingest, post_text(0, 2))).json()["detail"]["code"] == "already_exists"
    assert (await send_post(ingest, post_text(0, 1), title="Ուրիշ")).json()["detail"][
        "code"
    ] == "already_exists"


async def test_same_file_again_is_unchanged(ingest: AsyncClient) -> None:
    pdf = make_pdf([prose(1)])
    assert (await send_book(ingest, pdf, "book.pdf")).status_code == 202
    res = await send_book(ingest, pdf, "renamed.pdf")  # the file name is not content
    assert (res.status_code, res.json()["result"]) == (200, "unchanged")


async def test_put_replaces_the_content(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks
) -> None:
    writer = await processed_post(ingest, session_maker, storage_dir, post_text(0, 1, 2))
    old_keys = {c.s3_key for c in await chunks_of(session_maker, "parenting-post-1")}

    res = await send_post(ingest, post_text(0, 1, 7), method="PUT")
    assert res.status_code == 202, res.text
    assert res.json() == {
        "document_id": "parenting-post-1",
        "status": "received",
        "version": 2,
        "result": "replaced",
    }
    folder = storage_dir / "parenting-post-1"
    assert sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*")) == ["v2", "v2/original.md"]

    await worker.run_once(session_maker, LocalStorage(storage_dir), writer)
    body = (await ingest.get(DOC_URL)).json()
    assert (body["status"], body["version"], body["chunk_count"]) == ("ready", 2, 3)
    new_keys = {c.s3_key for c in await chunks_of(session_maker, "parenting-post-1")}
    assert len(old_keys - new_keys) == len(new_keys - old_keys) == 1  # one paragraph changed
    ours, in_kb = await indexed_keys(session_maker, writer, "parenting-post-1")
    assert ours == in_kb

    # and again: version 3, v2 folder gone
    assert (await send_post(ingest, post_text(5), method="PUT")).json()["version"] == 3
    assert sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*")) == ["v3", "v3/original.md"]


async def test_put_can_change_the_file_type(ingest: AsyncClient, storage_dir: Path, session_maker) -> None:
    assert (await send_book(ingest, make_pdf([prose(1)]), "book.pdf")).status_code == 202
    docx = make_docx([("h1", "Chapter"), ("p", "Some text about sleep.")])
    res = await send_book(ingest, docx, "book.docx", method="PUT")
    assert (res.status_code, res.json()["result"], res.json()["version"]) == (202, "replaced", 2)
    async with session_maker() as s:
        doc = (await s.execute(select(Document))).scalar_one()
    assert (doc.file_type, doc.file_path, doc.original_filename) == (
        "docx",
        "parenting-book-7/v2/original.docx",
        "book.docx",
    )
    assert [p.name for p in (storage_dir / "parenting-book-7").rglob("*") if p.is_file()] == ["original.docx"]


async def test_put_with_new_metadata_only_is_updated(
    ingest: AsyncClient, storage_dir: Path, session_maker
) -> None:
    assert (await send_post(ingest, "Տեքստ")).status_code == 202
    res = await send_post(ingest, "Տեքստ", method="PUT", title="Նոր վերնագիր", tags=["sleep"])
    assert (res.status_code, res.json()["result"], res.json()["version"]) == (202, "updated", 1)
    body = (await ingest.get(DOC_URL)).json()
    assert body["title"] == "Նոր վերնագիր"
    res = await send_post(ingest, "Տեքստ", method="PUT", title="Նոր վերնագիր", tags=["sleep"])
    assert (res.status_code, res.json()["result"]) == (200, "unchanged")
    assert [p.name for p in (storage_dir / "parenting-post-1").iterdir()] == ["original.md"]


async def test_put_errors(ingest: AsyncClient, session_maker) -> None:
    res = await send_post(ingest, "Տեքստ", method="PUT")
    assert (res.status_code, res.json()["detail"]["code"]) == (404, "not_found")
    assert (await send_post(ingest, "Առաջին")).status_code == 202
    assert (await send_post(ingest, "Երկրորդ", source_id="post-2")).status_code == 202
    res = await send_post(ingest, "Երկրորդ", method="PUT")  # post-2's content
    assert (res.status_code, res.json()["detail"]["code"]) == (409, "duplicate_content")


async def test_a_failed_replace_keeps_the_old_version(
    ingest: AsyncClient, storage_dir: Path, session_maker, monkeypatch
) -> None:
    assert (await send_post(ingest, "Առաջին")).status_code == 202

    async def broken(*args, **kwargs):
        raise RuntimeError("database is down")

    monkeypatch.setattr(service, "_changed", broken)
    with pytest.raises(RuntimeError):
        await send_post(ingest, "Երկրորդ", method="PUT")
    assert [p.name for p in (storage_dir / "parenting-post-1").iterdir()] == ["original.md"]
    assert (await ingest.get(DOC_URL)).json()["version"] == 1


@pytest.mark.parametrize("status", ["processing", "uploading"])
async def test_changes_while_the_worker_owns_the_document_are_busy(
    ingest: AsyncClient, session_maker, status
) -> None:
    assert (await send_post(ingest, "Տեքստ")).status_code == 202
    await set_status(session_maker, status)
    for res in [
        await send_post(ingest, "Նոր", method="PUT"),
        await ingest.patch(DOC_URL, json={"title": "Նոր"}),
        await ingest.delete(DOC_URL),
        await ingest.post(f"{DOC_URL}/archive"),
    ]:
        assert (res.status_code, res.json()["detail"]["code"]) == (409, "busy")


async def test_patch_metadata(ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks) -> None:
    writer = await processed_post(ingest, session_maker, storage_dir, post_text(0, 1))
    embedded = len(writer.ingested)

    # tags are not in the chunk text nor in the Knowledge Base metadata: nothing to upload again
    res = await ingest.patch(DOC_URL, json={"tags": ["sleep", "toddler"]})
    assert (res.status_code, res.json()["result"], res.json()["status"]) == (202, "updated", "received")
    await worker.run_once(session_maker, LocalStorage(storage_dir), writer)
    assert len(writer.ingested) == embedded

    # the url is in every chunk's metadata: re-uploaded under the same keys, nothing deleted
    res = await ingest.patch(DOC_URL, json={"url": "https://example.am/sleep"})
    assert res.status_code == 202
    await worker.run_once(session_maker, LocalStorage(storage_dir), writer)
    assert len(writer.ingested) == embedded + 2 and writer.deleted == []
    key = (await chunks_of(session_maker, "parenting-post-1"))[0].s3_key
    assert (
        json.loads(writer.objects[f"{key}.metadata.json"])["metadataAttributes"]["url"]
        == "https://example.am/sleep"
    )

    # null removes an optional field; the same values again change nothing
    assert (await ingest.patch(DOC_URL, json={"url": None})).json()["result"] == "updated"
    res = await ingest.patch(DOC_URL, json={"tags": ["sleep", "toddler"]})
    assert (res.status_code, res.json()["result"]) == (200, "unchanged")
    async with session_maker() as s:
        doc = (await s.execute(select(Document))).scalar_one()
    assert "url" not in doc.meta and doc.meta["tags"] == ["sleep", "toddler"]


@pytest.mark.parametrize(
    ("changes", "loc"),
    [
        ({"category": "school"}, ["body", "category"]),  # not allowed for the parenting app
        ({"title": None}, ["body", "title"]),  # required
        ({"title": ""}, ["body", "title"]),
        ({"colour": "red"}, ["body", "colour"]),  # unknown
        ({"source_id": "post-9"}, ["body", "source_id"]),  # identity can't change
        ({"source": "book"}, ["body", "source"]),
    ],
)
async def test_invalid_patch_is_422(ingest: AsyncClient, changes: dict, loc: list) -> None:
    assert (await send_post(ingest, "Տեքստ")).status_code == 202
    res = await ingest.patch(DOC_URL, json=changes)
    assert res.status_code == 422, res.text
    assert loc in [e["loc"] for e in res.json()["detail"]]
    assert (
        await ingest.patch("/api/ingest/documents/parenting/nope", json={"title": "x"})
    ).status_code == 404


async def test_delete_removes_everything(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks
) -> None:
    writer = await processed_post(ingest, session_maker, storage_dir, post_text(0, 1))
    res = await ingest.delete(DOC_URL)
    assert res.status_code == 200
    assert res.json() == {"document_id": "parenting-post-1", "status": "deleted", "removed_chunks": 2}
    assert (await ingest.get(DOC_URL)).status_code == 404
    assert not (storage_dir / "parenting-post-1").exists()
    assert writer.indexed  # still searchable until the worker's next pass
    assert (await worker.run_once(session_maker, LocalStorage(storage_dir), writer))["removed"] == 2
    assert writer.indexed == set() and writer.objects == {}
    assert (await ingest.delete(DOC_URL)).status_code == 404
    # the source_id can be used again
    assert (await send_post(ingest, post_text(0, 1))).json()["result"] == "created"


async def test_archive_and_restore(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks
) -> None:
    writer = await processed_post(ingest, session_maker, storage_dir, post_text(0, 1))
    storage = LocalStorage(storage_dir)

    res = await ingest.post(f"{DOC_URL}/archive")
    assert (res.status_code, res.json()["status"], res.json()["result"]) == (200, "archived", "archived")
    assert (await worker.run_once(session_maker, storage, writer))["removed"] == 2
    assert writer.indexed == set()
    assert (await status_of(session_maker, "parenting-post-1"))[0] == "archived"  # the worker leaves it alone
    chunks = (await ingest.get(f"{DOC_URL}/chunks")).json()["chunks"]
    assert len(chunks) == 2 and all(c["kb_status"] is None for c in chunks)  # kept for review
    assert (await ingest.post(f"{DOC_URL}/archive")).json()["result"] == "unchanged"

    res = await ingest.post(f"{DOC_URL}/restore")
    assert (res.status_code, res.json()["status"], res.json()["result"]) == (202, "received", "restored")
    await worker.run_once(session_maker, storage, writer)
    assert await status_of(session_maker, "parenting-post-1") == ("ready", None)
    ours, in_kb = await indexed_keys(session_maker, writer, "parenting-post-1")
    assert ours == in_kb and len(ours) == 2
    res = await ingest.post(f"{DOC_URL}/restore")
    assert (res.status_code, res.json()["detail"]["code"]) == (409, "not_archived")


async def test_a_replace_during_indexing_is_not_overwritten_by_the_poll(
    ingest: AsyncClient, storage_dir: Path, session_maker
) -> None:
    """The poll finishes a document only if it is still "ingesting"."""

    class ReplacedMeanwhile(FakeKnowledgeWriter):
        async def statuses(self, uris):
            await send_post(ingest, "Նոր տարբերակ", method="PUT")  # arrives while the poll is running
            return await super().statuses(uris)

    assert (await send_post(ingest, "Առաջին տարբերակ")).status_code == 202
    storage = LocalStorage(storage_dir)
    await worker.process_received(session_maker, storage, get_settings())
    writer = ReplacedMeanwhile()
    await worker.upload_chunked(session_maker, writer, get_settings())
    await worker.poll_ingesting(session_maker, writer, get_settings())
    body = (await ingest.get(DOC_URL)).json()
    assert (body["status"], body["version"]) == ("received", 2)
