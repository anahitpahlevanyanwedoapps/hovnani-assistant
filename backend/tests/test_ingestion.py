"""Ingestion API: POST /api/ingest/documents/{text,file} and GET /api/ingest/documents/{app}/{id}."""

import hashlib
import io
import json
import logging
import zipfile
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.settings import get_settings
from app.ingestion.api import service
from app.ingestion.models import Document
from tests.conftest import count_rows

TEXT_URL = "/api/ingest/documents/text"
FILE_URL = "/api/ingest/documents/file"

PDF_BYTES = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << >>\n%%EOF\n"
OLE_BYTES = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 64


def zip_bytes(*names: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        for name in names:
            zf.writestr(name, "<x/>")
    return buf.getvalue()


DOCX_BYTES = zip_bytes("word/document.xml")
XLSX_BYTES = zip_bytes("xl/workbook.xml")


def post_meta(**overrides) -> dict:
    meta = {
        "source_app": "parenting",
        "source_id": "post-1",
        "source": "post",
        "title": "Քնի մասին",
        "language": "hy",
        "category": "parenting",
        "published_at": "2026-11-30T10:00:00Z",
    }
    meta.update(overrides)
    return {k: v for k, v in meta.items() if v is not None}


def book_meta(**overrides) -> dict:
    meta = {
        "source_app": "parenting",
        "source_id": "book-1",
        "source": "book",
        "title": "Երեխայի զարգացումը",
        "language": "hy",
        "category": "parenting",
        "author": "Ա. Հեղինակ",
        "publisher": "Հրատ",
        "year": 2020,
        "isbn": "978-0-00-000000-0",
        "tags": ["sleep", "development"],
        "url": "https://example.am/book-1",
    }
    meta.update(overrides)
    return {k: v for k, v in meta.items() if v is not None}


async def send_text(client: AsyncClient, content: str = "Երեխան պետք է քնի։", fmt: str = "text", **meta):
    return await client.post(
        TEXT_URL, json={"metadata": post_meta(**meta), "content": content, "format": fmt}
    )


async def send_file(client: AsyncClient, metadata: dict | str, filename: str, data: bytes):
    meta = metadata if isinstance(metadata, str) else json.dumps(metadata)
    return await client.post(FILE_URL, data={"metadata": meta}, files={"file": (filename, data)})


def error_locs(res) -> list[tuple]:
    return [tuple(e["loc"]) for e in res.json()["detail"]]


# ---------- text endpoint ----------


async def test_text_post_is_stored(
    ingest: AsyncClient, storage_dir: Path, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    res = await send_text(ingest, "# Վերնագիր\n\nՏեքստ", fmt="markdown", tags=["sleep"], author="Մարիամ")
    assert res.status_code == 202, res.text
    assert res.json() == {
        "document_id": "parenting-post-1",
        "status": "received",
        "version": 1,
        "result": "created",
    }

    stored = storage_dir / "parenting-post-1" / "original.md"
    assert stored.read_text(encoding="utf-8") == "# Վերնագիր\n\nՏեքստ\n"
    async with session_maker() as s:
        doc = (await s.execute(select(Document))).scalar_one()
    assert (doc.source_app, doc.source_id, doc.source, doc.file_type) == ("parenting", "post-1", "post", "md")
    assert doc.file_path == "parenting-post-1/original.md"
    assert doc.status == "received" and doc.error is None
    assert doc.size_bytes == stored.stat().st_size
    assert doc.original_filename is None
    assert doc.meta == {"tags": ["sleep"], "published_at": "2026-11-30T10:00:00Z", "author": "Մարիամ"}
    assert doc.content_hash == hashlib.sha256(stored.read_bytes()).hexdigest()


async def test_armenian_source_id_is_slugged(ingest: AsyncClient) -> None:
    res = await send_text(ingest, source_id="Գրառում 42")
    assert res.status_code == 202, res.text
    assert res.json()["document_id"] == "parenting-grarhowm-42"


async def test_html_is_converted_to_markdown(ingest: AsyncClient, storage_dir: Path) -> None:
    html = (
        "<html><head><style>p{color:red}</style></head><body><script>alert('x')</script>"
        "<h1>Քուն</h1><p>Երեխան <b>պետք է</b> քնի։</p></body></html>"
    )
    res = await send_text(ingest, html, fmt="html")
    assert res.status_code == 202, res.text
    md = (storage_dir / "parenting-post-1" / "original.md").read_text(encoding="utf-8")
    assert md == "# Քուն\n\nԵրեխան **պետք է** քնի։\n"
    assert "alert" not in md and "color" not in md


@pytest.mark.parametrize(
    ("content", "fmt"), [("", "text"), ("   \n ", "markdown"), ("<script>x()</script>", "html")]
)
async def test_empty_content_is_422(ingest: AsyncClient, content: str, fmt: str) -> None:
    res = await send_text(ingest, content, fmt=fmt)
    assert res.status_code == 422
    assert ("body", "content") in error_locs(res)


async def test_too_long_text_is_413(
    ingest: AsyncClient, monkeypatch: pytest.MonkeyPatch, storage_dir
) -> None:
    monkeypatch.setattr(get_settings(), "ingest_max_text_chars", 10)
    res = await send_text(ingest, "x" * 11)
    assert res.status_code == 413
    assert res.json()["detail"]["code"] == "too_large"
    assert not storage_dir.exists()


async def test_text_endpoint_rejects_books(ingest: AsyncClient) -> None:
    res = await ingest.post(TEXT_URL, json={"metadata": book_meta(), "content": "text", "format": "text"})
    assert res.status_code == 422
    assert error_locs(res) == [("body", "metadata", "source")]


async def test_post_without_published_at_is_422(ingest: AsyncClient) -> None:
    res = await send_text(ingest, published_at=None)
    assert res.status_code == 422
    assert ("body", "metadata", "post", "published_at") in error_locs(res)


async def test_category_not_allowed_for_app_is_422(ingest: AsyncClient) -> None:
    res = await send_text(ingest, category="school")  # parenting may only write "parenting"
    assert res.status_code == 422
    assert error_locs(res) == [("body", "metadata", "post", "category")]
    assert "not allowed" in res.json()["detail"][0]["msg"]


async def test_category_that_is_not_an_enabled_collection_is_422(ingest: AsyncClient) -> None:
    # hovnani -> faith is in apps.yaml, but "faith" is not an enabled collection yet
    res = await send_text(ingest, source_app="hovnani", category="faith")
    assert res.status_code == 422
    assert error_locs(res) == [("body", "metadata", "post", "category")]


async def test_unknown_source_app_is_422(ingest: AsyncClient) -> None:
    res = await send_text(ingest, source_app="someone")
    assert res.status_code == 422
    assert ("body", "metadata", "post", "source_app") in error_locs(res)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source_id", ""),
        ("source_id", "x" * 101),
        ("source_id", "!!!"),
        ("title", ""),
        ("title", "x" * 201),
        ("language", "ru"),
        ("url", "ftp://example.am/x"),
        ("tags", [f"t{i}" for i in range(9)]),
        ("tags", ["x" * 51]),
    ],
)
async def test_invalid_common_fields_are_422(ingest: AsyncClient, field: str, value) -> None:
    res = await send_text(ingest, **{field: value})
    assert res.status_code == 422, (field, value)
    assert any(loc[:4] == ("body", "metadata", "post", field) for loc in error_locs(res))


async def test_unknown_metadata_field_is_422(ingest: AsyncClient) -> None:
    res = await send_text(ingest, color="blue")
    assert res.status_code == 422
    assert ("body", "metadata", "post", "color") in error_locs(res)


async def test_unknown_body_field_is_422(ingest: AsyncClient) -> None:
    body = {"metadata": post_meta(), "content": "text", "format": "text", "extra": 1}
    res = await ingest.post(TEXT_URL, json=body)
    assert res.status_code == 422
    assert ("body", "extra") in error_locs(res)


# ---------- duplicates and the create flow ----------


async def test_duplicate_source_id_is_409(ingest: AsyncClient, session_maker) -> None:
    assert (await send_text(ingest, "first")).status_code == 202
    res = await send_text(ingest, "a different text")
    assert res.status_code == 409
    assert res.json()["detail"]["code"] == "already_exists"
    assert "send it with PUT to replace it" in res.json()["detail"]["message"]
    assert await count_rows(session_maker, Document) == 1


async def test_same_source_id_in_another_app_is_fine(ingest: AsyncClient) -> None:
    assert (await send_text(ingest, "first")).status_code == 202
    res = await send_text(ingest, "second", source_app="school", category="school")
    assert res.status_code == 202, res.text
    assert res.json()["document_id"] == "school-post-1"


async def test_duplicate_content_is_409(ingest: AsyncClient) -> None:
    assert (await send_text(ingest, "same text", title="First title")).status_code == 202
    res = await send_text(ingest, "same text", source_id="post-2")
    assert res.status_code == 409
    assert res.json()["detail"] == {"code": "duplicate_content", "message": "Already added as 'First title'"}


async def test_source_ids_with_the_same_slug_are_409(ingest: AsyncClient) -> None:
    assert (await send_text(ingest, "one", source_id="Post 1")).status_code == 202
    res = await send_text(ingest, "two", source_id="post-1")
    assert res.status_code == 409
    assert res.json()["detail"]["code"] == "document_id_taken"


async def test_failed_insert_removes_the_file(
    ingest: AsyncClient, storage_dir: Path, monkeypatch: pytest.MonkeyPatch, session_maker
) -> None:
    async def broken_insert(session, document):
        raise RuntimeError("database is down")

    monkeypatch.setattr(service, "_insert", broken_insert)
    with pytest.raises(RuntimeError):
        await send_text(ingest)
    assert not (storage_dir / "parenting-post-1").exists()
    assert await count_rows(session_maker, Document) == 0


async def test_document_text_is_never_logged(ingest: AsyncClient, caplog: pytest.LogCaptureFixture) -> None:
    secret_text = "ԳԱՂՏՆԻ_ՏԵՔՍՏ unique-body-text"
    with caplog.at_level(logging.DEBUG, logger="app"):
        assert (await send_text(ingest, secret_text)).status_code == 202
        assert (await send_text(ingest, secret_text)).status_code == 200  # unchanged
        assert (await send_text(ingest, secret_text + " 2")).status_code == 409
    ours = " | ".join(r.getMessage() for r in caplog.records if r.name.startswith("app."))
    assert "parenting-post-1" in ours
    assert "unique-body-text" not in ours


# ---------- file endpoint ----------


@pytest.mark.parametrize(
    ("filename", "data", "ext"),
    [("Book.PDF", PDF_BYTES, "pdf"), ("book.docx", DOCX_BYTES, "docx"), ("table.xlsx", XLSX_BYTES, "xlsx")],
)
async def test_file_is_stored(
    ingest: AsyncClient, storage_dir: Path, session_maker, filename: str, data: bytes, ext: str
) -> None:
    res = await send_file(ingest, book_meta(), filename, data)
    assert res.status_code == 202, res.text
    assert res.json() == {
        "document_id": "parenting-book-1",
        "status": "received",
        "version": 1,
        "result": "created",
    }
    stored = storage_dir / "parenting-book-1" / f"original.{ext}"
    assert stored.read_bytes() == data
    assert [p.name for p in (storage_dir / "parenting-book-1").iterdir()] == [f"original.{ext}"]
    async with session_maker() as s:
        doc = (await s.execute(select(Document))).scalar_one()
    assert (doc.file_type, doc.original_filename, doc.size_bytes) == (ext, filename, len(data))
    assert doc.meta == {
        "url": "https://example.am/book-1",
        "tags": ["sleep", "development"],
        "author": "Ա. Հեղինակ",
        "publisher": "Հրատ",
        "year": 2020,
        "isbn": "978-0-00-000000-0",
    }


async def test_post_as_file_is_accepted(ingest: AsyncClient) -> None:
    res = await send_file(ingest, post_meta(), "post.pdf", PDF_BYTES)
    assert res.status_code == 202, res.text


async def test_book_without_author_is_422(ingest: AsyncClient, storage_dir: Path) -> None:
    res = await send_file(ingest, book_meta(author=None), "book.pdf", PDF_BYTES)
    assert res.status_code == 422
    assert ("body", "metadata", "book", "author") in error_locs(res)
    assert not storage_dir.exists()


async def test_book_category_not_allowed_is_422(ingest: AsyncClient) -> None:
    res = await send_file(ingest, book_meta(source_app="school"), "book.pdf", PDF_BYTES)
    assert res.status_code == 422
    assert error_locs(res) == [("body", "metadata", "book", "category")]


async def test_metadata_not_json_is_422(ingest: AsyncClient) -> None:
    res = await send_file(ingest, "{not json", "book.pdf", PDF_BYTES)
    assert res.status_code == 422
    assert error_locs(res)[0][:2] == ("body", "metadata")


async def test_missing_parts_are_422(ingest: AsyncClient) -> None:
    res = await ingest.post(FILE_URL, data={"metadata": json.dumps(book_meta())})
    assert res.status_code == 422
    assert error_locs(res) == [("body", "file")]
    res = await ingest.post(FILE_URL, files={"file": ("book.pdf", PDF_BYTES)})
    assert res.status_code == 422
    assert error_locs(res) == [("body", "metadata")]


async def test_empty_file_is_422(ingest: AsyncClient) -> None:
    res = await send_file(ingest, book_meta(), "book.pdf", b"")
    assert res.status_code == 422


@pytest.mark.parametrize(
    ("filename", "data", "message"),
    [
        ("book.doc", OLE_BYTES, ".doc (old Word/Excel format)"),
        ("table.xls", OLE_BYTES, ".xls (old Word/Excel format)"),
        ("book.txt", b"plain", "Only PDF, DOCX and XLSX"),
        ("book", PDF_BYTES, "Only PDF, DOCX and XLSX"),
        ("book.pdf", b"not a pdf at all", "not a PDF"),
        ("book.docx", PDF_BYTES, "not a valid .docx"),
        ("book.docx", XLSX_BYTES, "does not match its .docx"),
        ("table.xlsx", DOCX_BYTES, "does not match its .xlsx"),
        ("book.docx", OLE_BYTES, "old Word/Excel file"),
    ],
)
async def test_unsupported_files_are_415(
    ingest: AsyncClient, storage_dir: Path, filename: str, data: bytes, message: str
) -> None:
    res = await send_file(ingest, book_meta(), filename, data)
    assert res.status_code == 415, res.text
    assert res.json()["detail"]["code"] == "unsupported_file_type"
    assert message in res.json()["detail"]["message"]
    assert not storage_dir.exists()


async def test_too_big_file_is_413(ingest: AsyncClient, monkeypatch: pytest.MonkeyPatch, storage_dir) -> None:
    monkeypatch.setattr(get_settings(), "ingest_max_file_mb", 1)
    just_over = PDF_BYTES + b"0" * (1024 * 1024 - len(PDF_BYTES) + 1)
    res = await send_file(ingest, book_meta(), "book.pdf", just_over)
    assert res.status_code == 413
    assert res.json()["detail"]["code"] == "too_large"
    # refused from Content-Length alone, before reading the body
    res = await send_file(ingest, book_meta(), "book.pdf", b"%PDF" + b"0" * (2 * 1024 * 1024))
    assert res.status_code == 413
    assert not storage_dir.exists()
    # exactly at the limit is fine
    at_limit = PDF_BYTES + b"0" * (1024 * 1024 - len(PDF_BYTES))
    assert (await send_file(ingest, book_meta(), "book.pdf", at_limit)).status_code == 202


async def test_duplicate_file_is_409(ingest: AsyncClient) -> None:
    assert (await send_file(ingest, book_meta(), "book.pdf", PDF_BYTES)).status_code == 202
    res = await send_file(ingest, book_meta(source_id="book-2"), "copy.pdf", PDF_BYTES)
    assert res.status_code == 409
    assert res.json()["detail"]["code"] == "duplicate_content"
    res = await send_file(ingest, book_meta(), "other.pdf", PDF_BYTES + b"x")
    assert res.status_code == 409
    assert res.json()["detail"]["code"] == "already_exists"


async def test_failed_file_insert_removes_the_file(
    ingest: AsyncClient, storage_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken_insert(session, document):
        raise RuntimeError("database is down")

    monkeypatch.setattr(service, "_insert", broken_insert)
    with pytest.raises(RuntimeError):
        await send_file(ingest, book_meta(), "book.pdf", PDF_BYTES)
    assert not (storage_dir / "parenting-book-1").exists()


# ---------- GET status ----------


async def test_get_returns_status(ingest: AsyncClient) -> None:
    assert (await send_file(ingest, book_meta(source_id="Book/7"), "book.pdf", PDF_BYTES)).status_code == 202
    res = await ingest.get("/api/ingest/documents/parenting/Book/7")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["document_id"] == "parenting-book-7"
    assert {k: body[k] for k in ("source_app", "source_id", "source", "category", "file_type", "status")} == {
        "source_app": "parenting",
        "source_id": "Book/7",
        "source": "book",
        "category": "parenting",
        "file_type": "pdf",
        "status": "received",
    }
    assert body["title"] == "Երեխայի զարգացումը"
    assert body["error"] is None
    assert body["created_at"] and body["updated_at"]


async def test_get_unknown_or_other_apps_document_is_404(ingest: AsyncClient) -> None:
    assert (await send_text(ingest)).status_code == 202
    assert (await ingest.get("/api/ingest/documents/parenting/nope")).status_code == 404
    res = await ingest.get("/api/ingest/documents/school/post-1")  # same source_id, another app
    assert res.status_code == 404
    assert res.json()["detail"]["code"] == "not_found"
