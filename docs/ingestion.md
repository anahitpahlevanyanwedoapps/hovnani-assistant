# Ingestion

Content apps (Hovnani, Parenting, School) add documents here: a **post as text**, or a **book or post as a
file**. Two parts, each in its own folder of `backend/app/ingestion/` (which may become its own service later):

- **API** (`api/`): validates the metadata, stores the content as a file, saves a row in the SQLite table
  `documents` with status `received` and answers **202**. Tests: `backend/tests/test_ingestion.py`.
- **Pipeline** (`pipeline/`): a worker turns received documents into chunks and puts them in the Bedrock
  Knowledge Base ([Processing pipeline](#processing-pipeline)).

Documents can't be updated or deleted yet.

> **No authentication yet.** Anyone who can reach `/api/ingest/` can add documents. Add per-app API keys
> before real content apps or the internet can reach it.

Unlike the frontend API (`api-contract.md`), keys here are **snake_case**.

## Endpoints

All paths are under `/api` (nginx forwards `/api/` to the backend).

| Method | Path | Body | Success |
|---|---|---|---|
| POST | `/ingest/documents/text` | JSON `{metadata, content, format}`, posts only | `202 {document_id, status: "received"}` |
| POST | `/ingest/documents/file` | multipart: `metadata` (JSON string) + `file` (PDF, DOCX, XLSX) | `202 {document_id, status: "received"}` |
| GET | `/ingest/documents/{source_app}/{source_id}` | – | `200 {document_id, source_app, source_id, source, title, category, file_type, status, error, created_at, updated_at, chunk_count}` |
| GET | `/ingest/documents/{source_app}/{source_id}/chunks` | – | `200 {document_id, status, chunks: [{chunk_index, page, section, char_count, text, kb_status, kb_status_reason}]}` |

- **Text:** `format` is `text` | `markdown` | `html`. HTML is converted to Markdown with
  [markitdown](https://github.com/microsoft/markitdown), and scripts and styles are dropped. Text and Markdown are
  stored as they are. The result is trimmed and stored as UTF-8 Markdown. `metadata.source` must be `"post"`.
- **File:** the extension **and** the content must match. A PDF starts with `%PDF`. A DOCX is a zip containing
  `word/document.xml`. An XLSX is a zip containing `xl/workbook.xml`. The request needs a `Content-Length` header
  (curl and HTTP libraries send it), so an oversized upload is refused before it is read.
- `document_id` = `<source_app>-<slug(source_id)>`, lowercase ASCII with Armenian transliterated
  (`"Գրառում 42"` → `parenting-grarhowm-42`).

## Metadata

Unknown fields are rejected (422). A discriminated union on `source`:

| Field | Book | Post | Rules |
|---|---|---|---|
| `source_app` | required | required | `hovnani` \| `parenting` \| `school` (`backend/app/ingestion/apps.yaml`) |
| `source_id` | required | required | 1–100 chars, at least one letter or digit; the app's own id |
| `source` | `"book"` | `"post"` | |
| `title` | required | required | 1–200 chars |
| `language` | required | required | `hy` \| `en` |
| `category` | required | required | allowed for `source_app` in `apps.yaml` **and** an enabled collection in `app/knowledge/collections.yaml` |
| `url` | optional | optional | http/https |
| `tags` | optional | optional | 0–8 strings, 1–50 chars each |
| `author` | **required** | optional | 1–200 chars |
| `publisher` | optional | – | 1–200 chars |
| `year` | optional | – | integer |
| `isbn` | optional | – | up to 20 chars |
| `edition` | optional | – | up to 50 chars |
| `published_at` | – | **required** | ISO 8601 datetime |

Categories today: `parenting` → `parenting`, `school` → `school`. `hovnani` → `faith` is listed, but `faith` is
not an enabled collection yet, so Hovnani documents get 422 until it is added (`add-collection` skill).

The type-specific fields (`author`, `publisher`, `year`, `isbn`, `edition`, `published_at`, `url`, `tags`) are kept
in the `metadata` JSON column; the rest have their own columns.

## Examples

```bash
# a text post
curl -i http://localhost:8000/api/ingest/documents/text \
  -H "Content-Type: application/json" \
  -d '{"metadata": {"source_app": "parenting", "source_id": "post-42", "source": "post",
                    "title": "Քնի ռեժիմ", "language": "hy", "category": "parenting",
                    "published_at": "2026-11-30T10:00:00Z", "tags": ["sleep"]},
       "content": "<h1>Քուն</h1><p>Երեխան պետք է քնի։</p>", "format": "html"}'

# a PDF book
curl -i http://localhost:8000/api/ingest/documents/file \
  --form-string 'metadata={"source_app": "parenting", "source_id": "book-7", "source": "book",
                           "title": "Երեխայի զարգացումը", "language": "hy", "category": "parenting",
                           "author": "Ա. Հեղինակ", "year": 2020}' \
  -F "file=@book.pdf;type=application/pdf"

# its status
curl http://localhost:8000/api/ingest/documents/parenting/book-7
```

(Behind Docker/nginx use `http://localhost:8080`. On this dev machine the backend runs on `:8001`.)

## Errors

`422` uses FastAPI's usual format, `{"detail": [{"loc": ["body", "metadata", "post", "category"], "msg": …}]}`,
and `loc` names the field. Every other error is `{"detail": {"code": "...", "message": "..."}}`:

| Status | `code` | When |
|---|---|---|
| 409 | `already_exists` | same `source_app` + `source_id` ("updates are not supported yet") |
| 409 | `document_id_taken` | a different `source_id` that slugs to the same `document_id` (`Post 1` / `post-1`) |
| 409 | `duplicate_content` | the same app already sent the exact same content ("Already added as '<title>'") |
| 411 | `length_required` | file upload without `Content-Length` |
| 413 | `too_large` | text longer than `INGEST_MAX_TEXT_CHARS` (default 200 000 characters, counted as sent) or a file over `INGEST_MAX_FILE_MB` (default 20) |
| 415 | `unsupported_file_type` | not PDF/DOCX/XLSX, `.doc`/`.xls`, or content that doesn't match the extension |
| 404 | `not_found` | GET for an unknown document (or another app's `source_id`) |
| 422 | – | invalid metadata, books on the text endpoint, empty content, empty file |

## Storage

- `INGEST_STORAGE_DIR` (default `data/ingest/`, so `backend/data/ingest/` locally and the mounted `/app/data` volume
  in Docker) holds `<document_id>/original.md|pdf|docx|xlsx`. `documents.file_path` stores the relative key
  (`parenting-book-7/original.pdf`), so an S3 provider can use the same keys later (`Storage` interface in
  `app/ingestion/storage.py`).
- `content_hash` = sha256 of the stored file. Duplicate content is checked per app.
- Flow: duplicate checks → save the file → insert the row. If the insert fails, the file is deleted again.
- Logs contain ids, sizes and types only, never document text.
- nginx (`frontend/nginx.conf`) allows request bodies up to `client_max_body_size 10m`, so through Docker files
  over ~10 MB are refused by nginx until that limit is raised.

## Processing pipeline

Code: `backend/app/ingestion/pipeline/`. Tests: `backend/tests/test_ingestion_pipeline.py`. We chunk documents
**ourselves** (Bedrock's own chunking is generic) and Bedrock only embeds, stores and searches them: the Knowledge
Base data source for our files uses chunking strategy **none**, so every chunk file is one embedding.

```
received ─► 1 extract ─► 2 choose chunker ─► 3 split ─► 4 enrich ─► chunked ─► 5 upload + ingest ─► ingesting ─► ready
            extract.py    chunkers/__init__   chunkers/   enrich.py              kb_writer.py                   (failed)
```

| Step | What happens |
|---|---|
| 1. Extract (by **file type**) | PDF: text per page (pypdf) + bookmarks as chapters. DOCX: Markdown with Word headings as `#`/`##` (python-docx). XLSX: sheets with a header row (openpyxl). MD: as is. A PDF where most pages have no text fails with `no_text_layer` (scanned: run OCR first). |
| 2. Choose (by **source + file type**) | `CHUNKERS` table: book PDF/DOCX → `chunk_book`, post PDF/DOCX/MD → `chunk_post`, any XLSX → `chunk_table`. |
| 3. Split | **Book:** remove running headers/footers, page numbers and the table of contents, re-join PDF lines and hyphenated words, cut into sections (PDF bookmarks or DOCX headings), then cut long sections at paragraph → sentence (`։`, `.`) → word, with overlap. A chunk never crosses a section; each knows its start page. **Post:** one chunk if it fits, else paragraphs. **Table:** rows grouped, header row repeated, a row never cut. Uses LangChain's text splitters. |
| 4. Enrich | A context header on top of every chunk (`Գիրք: <title> — <author>` / `Բաժին: <chapter › section>`, or `Գրառում: <title>` / `Հրապարակված: <date>`), embedded with the text. Metadata per chunk: `collection`, `source_type`, `title`, `author`, `url`, `document_id`, `page`, `section`, `chunk_index`, `language`, `source_app`, `published_at` (strings, [knowledge-contract.md](knowledge-contract.md)). |
| 5. Upload + ingest | Each chunk = `s3://<INGEST_S3_BUCKET>/<INGEST_S3_PREFIX><collection>/<books\|posts>/<document_id>/chunk-0007.md` + `chunk-0007.md.metadata.json`, then `IngestKnowledgeBaseDocuments` (10 per call). The worker polls `GetKnowledgeBaseDocuments` until every chunk is `INDEXED` → `ready`. |

Chunks are stored in the SQLite table `document_chunks` (exact uploaded text, page, section, S3 key, Bedrock
status), so they can be reviewed before anything is uploaded:
`GET /api/ingest/documents/{source_app}/{source_id}/chunks`.

### Statuses

| Status | Meaning |
|---|---|
| `received` | stored by the API, waiting for the worker |
| `processing` | extracting and chunking |
| `chunked` | chunks saved; **final while `KB_WRITER_PROVIDER=none`** (the default): review them first |
| `uploading` | writing chunk files to S3 and asking Bedrock to index them |
| `ingesting` | Bedrock is indexing; the worker polls every chunk |
| `ready` | every chunk is indexed and searchable |
| `failed` | `error` says why: `no_text_layer`, `encrypted_pdf`, `unreadable_*`, `empty_document`, `too_many_chunks`, `kb_upload_failed`, `kb_failed`, `kb_timeout`, `internal_error` |

Throttling or network errors during upload send the document back to `chunked` (`error: retrying: …`) and it is
tried again; AccessDenied / validation errors fail it.

### Running the worker

- In the backend: `INGEST_WORKER_ENABLED=true` (one background task; the backend runs one uvicorn process).
  A document left in `processing` / `uploading` by a restart is picked up again on start.
- By hand (in `backend/`):

```powershell
uv run python -m app.ingestion.pipeline.worker --once
uv run python -m app.ingestion.pipeline.worker --reprocess parenting-book-7
```

`--reprocess` sends a document back to `received` (after changing the chunk settings, say); its chunks are rebuilt.

### Settings

| Setting | Default | |
|---|---|---|
| `INGEST_WORKER_ENABLED` | `false` | run the worker inside the backend |
| `INGEST_WORKER_INTERVAL_SECONDS` | `10` | pause between passes when there is nothing to do |
| `INGEST_CHUNK_MAX_CHARS` / `INGEST_CHUNK_OVERLAP_CHARS` | `1000` / `150` | chunk body size; Cohere Embed Multilingual v3 reads at most 512 tokens, so keep chunks well under that. **Tune with the evaluation set** |
| `INGEST_MAX_CHUNKS` | `3000` | a document with more chunks fails |
| `KB_WRITER_PROVIDER` | `none` | `none` (stop at `chunked`), `fake` (tests; refused in production), `bedrock` |
| `INGEST_S3_BUCKET`, `INGEST_S3_PREFIX` | –, `chunks/` | where chunk files go |
| `BEDROCK_KB_DATA_SOURCE_ID` | – | the data source (in `BEDROCK_KB_ID`) that reads `INGEST_S3_PREFIX` with chunking strategy **none** |
| `INGEST_KB_TIMEOUT_MINUTES` | `30` | a document not indexed by then fails |

### Before turning on `KB_WRITER_PROVIDER=bedrock` (one-time AWS setup, by hand)

1. In the existing Knowledge Base, create a **new S3 data source** on the bucket with inclusion prefix `chunks/`
   and chunking strategy **No chunking**. The chunking strategy of a data source can't be changed later.
2. Make sure the **old data source does not also read `chunks/`** (give it an inclusion prefix, or retire it once
   the documents are re-ingested), or every chunk is indexed twice.
3. Give the backend's instance role `s3:PutObject` on `arn:aws:s3:::<bucket>/chunks/*` and
   `bedrock:IngestKnowledgeBaseDocuments` + `bedrock:GetKnowledgeBaseDocuments` on the Knowledge Base.
4. Set `KB_WRITER_PROVIDER=bedrock`, `INGEST_S3_BUCKET`, `BEDROCK_KB_DATA_SOURCE_ID` (production: the GitHub
   secret `BACKEND_ENV`), then run the evaluation to compare against the current Knowledge Base.

## What comes next

1. Authentication: per-app API keys (`X-API-Key`), with `source_app` taken from the key, not the body.
2. Update (same `source_id` → new version: delete the old chunks from S3 and the Knowledge Base with
   `DeleteKnowledgeBaseDocuments`, then upload the new ones) and delete.
3. AI steps, if the evaluation shows they help: a one-sentence context per chunk written by a model, auto-tags
   (age group). That is where LangGraph would fit; the steps above stay plain code.
4. An S3 `Storage` provider for the original files, if the backend moves off one instance.
