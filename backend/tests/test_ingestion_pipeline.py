"""Ingestion pipeline (app/ingestion/pipeline): extract -> choose chunker -> split -> enrich -> upload ->
ingest. No AWS: the Knowledge Base writer is the fake one (or a stub)."""

import json
import logging
from datetime import timedelta
from pathlib import Path

import pytest
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.chat.ai.knowledge import kb
from app.core.settings import Settings, get_settings
from app.ingestion.models import Document, DocumentChunk, FileType
from app.ingestion.pipeline import worker
from app.ingestion.pipeline.chunkers import CHUNKERS, choose_chunker
from app.ingestion.pipeline.chunkers.book import chunk_book, looks_like_toc
from app.ingestion.pipeline.chunkers.common import reflow_pdf_lines, split
from app.ingestion.pipeline.chunkers.post import chunk_post
from app.ingestion.pipeline.chunkers.table import chunk_table
from app.ingestion.pipeline.enrich import DocumentInfo, header, kb_metadata, s3_key
from app.ingestion.pipeline.extract import extract
from app.ingestion.pipeline.kb_writer import FakeKnowledgeWriter, WriterError
from app.ingestion.pipeline.types import Chunk, ChunkSettings, Extracted, PipelineError
from app.ingestion.storage import LocalStorage
from tests.ingestion_files import make_docx, make_pdf, make_xlsx

CFG = ChunkSettings(max_chars=300, overlap_chars=40)

WORDS = [
    "alpha",
    "bravo",
    "charlie",
    "delta",
    "echo",
    "foxtrot",
    "golf",
    "hotel",
    "india",
    "juliet",
    "kilo",
    "lima",
    "mike",
    "november",
    "oscar",
    "papa",
]


def prose(seed: int, sentences: int = 4) -> list[str]:
    """Distinct ASCII lines (PDF text), different on every page so nothing looks like a running header."""
    lines = []
    for s in range(sentences):
        words = [WORDS[(seed * 7 + s * 3 + i) % len(WORDS)] for i in range(14)]
        lines.append(f"Page {seed} sentence {s} " + " ".join(words[:7]))
        lines.append(" ".join(words[7:]) + ".")
    return lines


# ---------- choosing the chunker ----------


def test_every_source_and_file_type_has_a_chunker() -> None:
    for source in ("book", "post"):
        for file_type in FileType:
            assert (source, file_type) in CHUNKERS
    assert choose_chunker("post", "md") is chunk_post
    assert choose_chunker("post", "pdf") is chunk_post
    assert choose_chunker("book", "pdf") is chunk_book
    assert choose_chunker("book", "docx") is chunk_book
    assert choose_chunker("book", "xlsx") is chunk_table
    assert choose_chunker("post", "xlsx") is chunk_table


# ---------- splitting ----------


def test_split_respects_size_and_prefers_sentence_ends() -> None:
    text = " ".join(f"Նախադասություն {i} շատ կարևոր տեղեկություն է պարունակում։" for i in range(30))
    pieces = split(text, CFG)
    assert len(pieces) > 1
    assert all(len(p) <= CFG.max_chars for _, p in pieces)
    assert all(p.endswith("։") for _, p in pieces[:-1])
    for start, piece in pieces:  # offsets point at the piece in the original text
        assert text[start : start + 20] == piece[:20]


def test_reflow_joins_lines_and_hyphenated_words() -> None:
    text = (
        "The first line of a paragraph is long enough to look normal\n"
        "and it contin-\nues on the next line without stopping here.\n"
        "End.\nA new paragraph starts on this line and it is also long\nenough."
    )
    assert reflow_pdf_lines(text) == (
        "The first line of a paragraph is long enough to look normal and it continues on the next line "
        "without stopping here. End.\n\nA new paragraph starts on this line and it is also long enough."
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Contents\nIntro 1\nChapter 5", True),
        ("Բովանդակություն\nՆերածություն 3", True),
        ("Intro ..... 1\nOne ..... 4\nTwo ..... 9\nThree ..... 12\nFour ..... 20", True),
        ("A normal page of text.\nIt talks about sleep.\nNothing like a table of contents here.", False),
    ],
)
def test_looks_like_toc(text: str, expected: bool) -> None:
    assert looks_like_toc(text) is expected


# ---------- posts ----------


def test_short_post_is_one_chunk() -> None:
    chunks = chunk_post(Extracted(markdown="Կարճ գրառում քնի մասին։\n\nԵրկրորդ պարբերություն։"), CFG)
    assert [c.text for c in chunks] == ["Կարճ գրառում քնի մասին։\n\nԵրկրորդ պարբերություն։"]
    assert (chunks[0].index, chunks[0].page, chunks[0].section) == (0, None, None)


def test_long_post_is_cut_at_paragraphs() -> None:
    paragraphs = [f"Պարբերություն {i}։ " + "Տեքստ " * 30 for i in range(4)]
    chunks = chunk_post(Extracted(markdown="\n\n".join(paragraphs)), CFG)
    assert len(chunks) >= 4
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert all(len(c.text) <= CFG.max_chars for c in chunks)
    assert all(c.section is None for c in chunks)  # posts have no sections, even with # lines


def test_empty_post_fails() -> None:
    with pytest.raises(PipelineError) as exc:
        chunk_post(Extracted(markdown="  \n "), CFG)
    assert exc.value.code == "empty_document"


# ---------- books: PDF ----------


def book_pdf(with_outline: bool = True) -> bytes:
    pages = [
        [
            "Contents",
            "Chapter One ........ 2",
            "Chapter Two ........ 3",
            "Part A ........ 4",
            "Index ........ 9",
        ],
        ["The Sleep Book", *prose(2), "2"],
        ["The Sleep Book", *prose(3), "3"],
        ["The Sleep Book", *prose(4), "4"],
        ["The Sleep Book", *prose(5), "5"],
    ]
    outline = [(0, "Chapter One", 2), (0, "Chapter Two", 3), (1, "Part A", 4)] if with_outline else []
    return make_pdf(pages, outline)


def extract_bytes(tmp_path: Path, name: str, data: bytes, file_type: str) -> Extracted:
    path = tmp_path / name
    path.write_bytes(data)
    return extract(path, file_type)


def test_pdf_book_sections_pages_and_cleanup(tmp_path: Path) -> None:
    extracted = extract_bytes(tmp_path, "book.pdf", book_pdf(), "pdf")
    assert [(o.level, o.title, o.page) for o in extracted.outline] == [
        (0, "Chapter One", 2),
        (0, "Chapter Two", 3),
        (1, "Part A", 4),
    ]
    chunks = chunk_book(extracted, CFG)
    text = "\n".join(c.text for c in chunks)
    assert "Contents" not in text and "........" not in text  # table of contents page dropped
    assert "The Sleep Book" not in text  # running header removed
    assert "Page 2 sentence 0" in text and "Page 5 sentence 3" in text
    by_page = {c.page: c.section for c in chunks}
    assert by_page[2] == "Chapter One"
    assert by_page[3] == "Chapter Two"
    assert by_page[4] == "Chapter Two › Part A"
    assert by_page[5] == "Chapter Two › Part A"
    for chunk in chunks:  # a chunk starts on the page it says
        assert f"Page {chunk.page} sentence" in chunk.text[:40] or chunk.text[:20] in "".join(
            prose(chunk.page)
        )
        assert len(chunk.text) <= CFG.max_chars
    assert [c.index for c in chunks] == list(range(len(chunks)))


def test_pdf_book_without_bookmarks_is_one_section(tmp_path: Path) -> None:
    chunks = chunk_book(extract_bytes(tmp_path, "book.pdf", book_pdf(with_outline=False), "pdf"), CFG)
    assert {c.section for c in chunks} == {None}
    assert {c.page for c in chunks} == {2, 3, 4, 5}


def test_scanned_pdf_fails(tmp_path: Path) -> None:
    pdf = make_pdf([[""], [""], ["x"], ["Some real text on one page that is long enough to count."]])
    with pytest.raises(PipelineError) as exc:
        extract_bytes(tmp_path, "scan.pdf", pdf, "pdf")
    assert exc.value.code == "no_text_layer"
    assert "OCR" in exc.value.message


def test_post_as_pdf_keeps_pages(tmp_path: Path) -> None:
    pdf = make_pdf([prose(1, 2), prose(2, 2)])
    chunks = chunk_post(extract_bytes(tmp_path, "post.pdf", pdf, "pdf"), ChunkSettings(120, 0))
    assert chunks[0].page == 1
    assert chunks[-1].page == 2


# ---------- books: DOCX ----------


def test_docx_book_sections_from_headings(tmp_path: Path) -> None:
    data = make_docx(
        [
            ("h1", "Բովանդակություն"),
            ("p", "Գլուխ 1 .... 2"),
            ("h1", "Գլուխ 1"),
            ("p", "Ներածություն գլխի մասին։"),
            ("h2", "Քուն"),
            ("p", "Քնի մասին տեքստ։"),
            ("li", "Առաջին կետ"),
            ("table", "Տարիք|Ժամ;1|14;5|11"),
            ("h2", "Սնունդ"),
            ("p", "Սննդի մասին տեքստ։"),
        ]
    )
    chunks = chunk_book(extract_bytes(tmp_path, "book.docx", data, "docx"), CFG)
    assert [(c.section, c.text.split("\n")[0]) for c in chunks] == [
        ("Գլուխ 1", "Ներածություն գլխի մասին։"),
        ("Գլուխ 1 › Քուն", "Քնի մասին տեքստ։"),
        ("Գլուխ 1 › Սնունդ", "Սննդի մասին տեքստ։"),
    ]
    assert "- Առաջին կետ" in chunks[1].text
    assert "| Տարիք | Ժամ |\n|---|---|\n| 1 | 14 |" in chunks[1].text
    assert all(c.page is None for c in chunks)


# ---------- tables ----------


def test_xlsx_rows_grouped_with_header_repeated(tmp_path: Path) -> None:
    data = make_xlsx(
        {
            "Քուն": [
                ["Տարիք", "Ժամ", None],
                [1, 14, None],
                [None, None, None],
                [5, 11, None],
                [10, 9.5, None],
            ],
            "Empty": [],
        }
    )
    chunks = chunk_table(extract_bytes(tmp_path, "t.xlsx", data, "xlsx"), ChunkSettings(45, 0))
    head = "| Տարիք | Ժամ |\n|---|---|"
    assert [c.text for c in chunks] == [f"{head}\n| 1 | 14 |", f"{head}\n| 5 | 11 |", f"{head}\n| 10 | 9.5 |"]
    assert {c.section for c in chunks} == {"Քուն"}


# ---------- enrich ----------


def doc_info(source: str = "book", **meta) -> DocumentInfo:
    return DocumentInfo(
        pk=None,
        document_id="parenting-book-7",
        source_app="parenting",
        source_id="book-7",
        source=source,
        title="Երեխայի զարգացումը",
        language="hy",
        category="parenting",
        meta=meta,
        file_type="pdf",
        file_path="parenting-book-7/original.pdf",
    )


def test_header_for_book_and_post() -> None:
    chunk = Chunk(index=3, text="...", page=12, section="Գլուխ 3 › Քուն")
    assert header(doc_info(author="Ա. Հեղինակ"), chunk) == (
        "Գիրք: Երեխայի զարգացումը — Ա. Հեղինակ\nԲաժին: Գլուխ 3 › Քուն"
    )
    post = doc_info("post", published_at="2026-11-30T10:00:00Z")
    assert header(post, Chunk(index=0, text="...")) == "Գրառում: Երեխայի զարգացումը\nՀրապարակված: 2026-11-30"


def test_kb_metadata_is_strings_only_and_follows_the_contract() -> None:
    meta = kb_metadata(doc_info(author="Ա. Հ.", url="https://example.am/b"), 12, "Գլուխ 3")
    assert meta == {
        "collection": "parenting",
        "source_type": "book",
        "title": "Երեխայի զարգացումը",
        "author": "Ա. Հ.",
        "url": "https://example.am/b",
        "document_id": "parenting-book-7",
        "source_app": "parenting",
        "language": "hy",
        "page": "12",
        "section": "Գլուխ 3",
        "age_group": "all",  # no topics: an empty value is left out
    }
    assert "page" not in kb_metadata(doc_info(), None, None)
    # named by the chunk's content hash, not its position
    assert s3_key("chunks/", doc_info(), "0123456789abcdef" * 4) == (
        "chunks/parenting/books/parenting-book-7/0123456789abcdef.md"
    )


def test_kb_reads_our_page_attribute() -> None:
    result = {"content": {"text": "t"}, "metadata": {"title": "T", "page": "12", "collection": "parenting"}}
    assert kb._to_passage(result, 0, "parenting")["page"] == 12
    bedrock_page = {"content": {"text": "t"}, "metadata": {kb.PAGE_KEY: 3.0, "page": "12"}}
    assert kb._to_passage(bedrock_page, 0, "parenting")["page"] == 3  # Bedrock's own key wins


# ---------- settings ----------


def test_bedrock_writer_needs_its_settings() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(secret_key="k" * 40, kb_writer_provider="bedrock", aws_region="eu-central-1")
    assert "INGEST_S3_BUCKET" in str(exc.value) and "BEDROCK_KB_DATA_SOURCE_ID" in str(exc.value)


def test_production_refuses_the_fake_writer() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(
            secret_key="k" * 40,
            environment="production",
            llm_provider="bedrock",
            bedrock_model_id="m",
            emergency_provider="llm",
            guardrail_provider="bedrock",
            bedrock_guardrail_id="g",
            bedrock_guardrail_version="1",
            router_provider="llm",
            knowledge_provider="bedrock",
            bedrock_kb_id="kb",
            aws_region="eu-central-1",
            kb_writer_provider="fake",
        )
    assert "KB_WRITER_PROVIDER=fake" in str(exc.value)


# ---------- the worker, end to end ----------

FILE_URL = "/api/ingest/documents/file"
TEXT_URL = "/api/ingest/documents/text"


def book_meta(**overrides) -> dict:
    meta = {
        "source_app": "parenting",
        "source_id": "book-7",
        "source": "book",
        "title": "The Sleep Book",
        "language": "en",
        "category": "parenting",
        "author": "A. Author",
    }
    return {**meta, **overrides}


async def add_book(client: AsyncClient, data: bytes | None = None, filename: str = "book.pdf", **meta):
    res = await client.post(
        FILE_URL,
        data={"metadata": json.dumps(book_meta(**meta))},
        files={"file": (filename, data or book_pdf())},
    )
    assert res.status_code == 202, res.text
    return res.json()["document_id"]


async def add_post(client: AsyncClient, content: str = "Կարճ գրառում։", **meta) -> str:
    metadata = {
        "source_app": "parenting",
        "source_id": "post-1",
        "source": "post",
        "title": "Քնի մասին",
        "language": "hy",
        "category": "parenting",
        "published_at": "2026-11-30T10:00:00Z",
        **meta,
    }
    res = await client.post(TEXT_URL, json={"metadata": metadata, "content": content, "format": "markdown"})
    assert res.status_code == 202, res.text
    return res.json()["document_id"]


async def status_of(sessions: async_sessionmaker[AsyncSession], document_id: str) -> tuple[str, str | None]:
    async with sessions() as s:
        doc = (await s.execute(select(Document).where(Document.document_id == document_id))).scalar_one()
        return doc.status, doc.error


async def chunks_of(sessions: async_sessionmaker[AsyncSession], document_id: str) -> list[DocumentChunk]:
    async with sessions() as s:
        doc = (await s.execute(select(Document).where(Document.document_id == document_id))).scalar_one()
        rows = await s.execute(
            select(DocumentChunk)
            .where(DocumentChunk.document_pk == doc.id)
            .order_by(DocumentChunk.chunk_index)
        )
        return list(rows.scalars())


@pytest.fixture
def small_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "ingest_chunk_max_chars", 300)
    monkeypatch.setattr(settings, "ingest_chunk_overlap_chars", 40)


async def test_full_flow_with_the_fake_writer(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks
) -> None:
    document_id = await add_book(ingest, url="https://example.am/book")
    writer = FakeKnowledgeWriter()
    storage = LocalStorage(storage_dir)

    assert await worker.run_once(session_maker, storage, writer) == {
        "chunked": 1,
        "removed": 0,
        "uploaded": 1,
        "finished": 1,
    }
    assert await status_of(session_maker, document_id) == ("ready", None)

    chunks = await chunks_of(session_maker, document_id)
    assert len(chunks) >= 4
    for chunk in chunks:
        assert chunk.text.startswith("Book: The Sleep Book — A. Author\nSection: ")
        assert chunk.kb_status == "INDEXED"
        assert chunk.s3_key == f"chunks/parenting/books/{document_id}/{chunk.content_hash[:16]}.md"
        assert writer.objects[chunk.s3_key].decode() == chunk.text
        attributes = json.loads(writer.objects[f"{chunk.s3_key}.metadata.json"])["metadataAttributes"]
        assert attributes["collection"] == "parenting"
        assert attributes["document_id"] == document_id
        assert attributes["page"] == str(chunk.page)
        assert attributes["url"] == "https://example.am/book"
        assert all(isinstance(v, str) for v in attributes.values())

    # the review endpoints
    res = await ingest.get("/api/ingest/documents/parenting/book-7")
    assert (res.json()["status"], res.json()["chunk_count"]) == ("ready", len(chunks))
    res = await ingest.get("/api/ingest/documents/parenting/book-7/chunks")
    assert res.status_code == 200
    body = res.json()
    assert body["document_id"] == document_id
    assert [c["chunk_index"] for c in body["chunks"]] == list(range(len(chunks)))
    assert body["chunks"][0]["section"] == "Chapter One" and body["chunks"][0]["page"] == 2

    # nothing left to do
    assert await worker.run_once(session_maker, storage, writer) == {
        "chunked": 0,
        "removed": 0,
        "uploaded": 0,
        "finished": 0,
    }


async def test_post_flow_is_one_chunk(ingest: AsyncClient, storage_dir: Path, session_maker) -> None:
    document_id = await add_post(ingest)
    writer = FakeKnowledgeWriter()
    await worker.run_once(session_maker, LocalStorage(storage_dir), writer)
    assert (await status_of(session_maker, document_id))[0] == "ready"
    chunks = await chunks_of(session_maker, document_id)
    assert [c.text for c in chunks] == ["Գրառում: Քնի մասին\nՀրապարակված: 2026-11-30\n\nԿարճ գրառում։"]
    assert chunks[0].s3_key == f"chunks/parenting/posts/parenting-post-1/{chunks[0].content_hash[:16]}.md"


async def test_no_writer_stops_at_chunked(ingest: AsyncClient, storage_dir: Path, session_maker) -> None:
    document_id = await add_post(ingest)
    assert await worker.run_once(session_maker, LocalStorage(storage_dir), None) == {
        "chunked": 1,
        "removed": 0,
        "uploaded": 0,
        "finished": 0,
    }
    assert await status_of(session_maker, document_id) == ("chunked", None)
    assert [c.s3_key for c in await chunks_of(session_maker, document_id)] == [None]


async def test_chunks_endpoint_before_processing(ingest: AsyncClient) -> None:
    await add_post(ingest)
    res = await ingest.get("/api/ingest/documents/parenting/post-1/chunks")
    assert res.json() == {"document_id": "parenting-post-1", "status": "received", "chunks": []}
    assert (await ingest.get("/api/ingest/documents/parenting/nope/chunks")).status_code == 404


async def test_scanned_pdf_fails_with_a_clear_error(
    ingest: AsyncClient, storage_dir: Path, session_maker
) -> None:
    pdf = make_pdf([[""], [""], ["Only one page has some text in it, the rest are images."]])
    document_id = await add_book(ingest, data=pdf)
    await worker.run_once(session_maker, LocalStorage(storage_dir), FakeKnowledgeWriter())
    status, error = await status_of(session_maker, document_id)
    assert status == "failed"
    assert error.startswith("no_text_layer: ")


async def test_too_many_chunks_fails(
    ingest: AsyncClient, storage_dir: Path, session_maker, small_chunks, monkeypatch
) -> None:
    monkeypatch.setattr(get_settings(), "ingest_max_chunks", 2)
    document_id = await add_book(ingest)
    await worker.run_once(session_maker, LocalStorage(storage_dir), None)
    status, error = await status_of(session_maker, document_id)
    assert status == "failed" and error.startswith("too_many_chunks: ")
    assert await chunks_of(session_maker, document_id) == []


async def test_unexpected_error_fails_without_details(
    ingest: AsyncClient, storage_dir: Path, session_maker, monkeypatch
) -> None:
    document_id = await add_post(ingest)

    def broken(*args):
        raise RuntimeError("secret document text")

    monkeypatch.setattr(worker, "build_chunks", broken)
    await worker.run_once(session_maker, LocalStorage(storage_dir), None)
    assert await status_of(session_maker, document_id) == ("failed", "internal_error: RuntimeError")


class StubWriter(FakeKnowledgeWriter):
    def __init__(
        self, put_error: WriterError | None = None, status: tuple[str, str | None] = ("INDEXED", None)
    ):
        super().__init__()
        self.put_error = put_error
        self.status = status

    async def put_chunk(self, key, text, attributes):
        if self.put_error:
            raise self.put_error
        return await super().put_chunk(key, text, attributes)

    async def statuses(self, uris):
        return dict.fromkeys(uris, self.status)


async def test_permanent_upload_error_fails(ingest: AsyncClient, storage_dir: Path, session_maker) -> None:
    document_id = await add_post(ingest)
    writer = StubWriter(put_error=WriterError("AccessDenied", "no s3:PutObject"))
    await worker.run_once(session_maker, LocalStorage(storage_dir), writer)
    status, error = await status_of(session_maker, document_id)
    assert status == "failed"
    assert error == "kb_upload_failed: AccessDenied: no s3:PutObject"


async def test_transient_upload_error_is_retried(
    ingest: AsyncClient, storage_dir: Path, session_maker
) -> None:
    document_id = await add_post(ingest)
    writer = StubWriter(put_error=WriterError("ThrottlingException", "slow down"))
    storage = LocalStorage(storage_dir)
    await worker.run_once(session_maker, storage, writer)
    status, error = await status_of(session_maker, document_id)
    assert status == "chunked" and error.startswith("retrying: ThrottlingException")
    writer.put_error = None
    await worker.run_once(session_maker, storage, writer)
    assert await status_of(session_maker, document_id) == ("ready", None)


async def test_kb_indexing_failure_fails_the_document(
    ingest: AsyncClient, storage_dir: Path, session_maker
) -> None:
    document_id = await add_post(ingest)
    writer = StubWriter(status=("FAILED", "metadata file is invalid"))
    await worker.run_once(session_maker, LocalStorage(storage_dir), writer)
    status, error = await status_of(session_maker, document_id)
    assert status == "failed"
    assert error == "kb_failed: 1 of 1 chunks not indexed (chunk 0: FAILED, metadata file is invalid)"
    assert (await chunks_of(session_maker, document_id))[0].kb_status_reason == "metadata file is invalid"


async def test_kb_indexing_timeout(ingest: AsyncClient, storage_dir: Path, session_maker) -> None:
    document_id = await add_post(ingest)
    writer = StubWriter(status=("IN_PROGRESS", None))
    storage = LocalStorage(storage_dir)
    await worker.run_once(session_maker, storage, writer)
    assert (await status_of(session_maker, document_id))[0] == "ingesting"
    async with session_maker() as s:  # pretend it started long ago
        await s.execute(
            update(Document).values(
                updated_at=worker._now() - timedelta(minutes=get_settings().ingest_kb_timeout_minutes + 1)
            )
        )
        await s.commit()
    await worker.run_once(session_maker, storage, writer)
    status, error = await status_of(session_maker, document_id)
    assert status == "failed" and error.startswith("kb_timeout: 0 of 1 chunks indexed")


async def test_interrupted_documents_are_recovered(ingest: AsyncClient, session_maker) -> None:
    first = await add_post(ingest)
    second = await add_post(ingest, source_id="post-2", content="Ուրիշ գրառում։")
    async with session_maker() as s:
        await s.execute(update(Document).where(Document.document_id == first).values(status="processing"))
        await s.execute(update(Document).where(Document.document_id == second).values(status="uploading"))
        await s.commit()
    await worker.recover_interrupted(session_maker)
    assert (await status_of(session_maker, first))[0] == "received"
    assert (await status_of(session_maker, second))[0] == "chunked"


async def test_reprocess_rebuilds_the_chunks(
    ingest: AsyncClient, storage_dir: Path, session_maker, monkeypatch
) -> None:
    document_id = await add_book(ingest)
    storage = LocalStorage(storage_dir)
    monkeypatch.setattr(get_settings(), "ingest_chunk_max_chars", 2000)
    await worker.run_once(session_maker, storage, None)
    few = len(await chunks_of(session_maker, document_id))
    monkeypatch.setattr(get_settings(), "ingest_chunk_max_chars", 250)
    assert await worker.reprocess(session_maker, document_id) is True
    assert await worker.reprocess(session_maker, "nope") is False
    await worker.run_once(session_maker, storage, None)
    chunks = await chunks_of(session_maker, document_id)
    assert len(chunks) > few
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))


async def test_worker_never_logs_document_text(
    ingest: AsyncClient, storage_dir: Path, session_maker, caplog: pytest.LogCaptureFixture
) -> None:
    document_id = await add_post(ingest, content="ԳԱՂՏՆԻ unique-secret-body")
    with caplog.at_level(logging.DEBUG, logger="app"):
        await worker.run_once(session_maker, LocalStorage(storage_dir), FakeKnowledgeWriter())
    ours = " | ".join(r.getMessage() for r in caplog.records if r.name.startswith("app."))
    assert document_id in ours
    assert "unique-secret-body" not in ours
