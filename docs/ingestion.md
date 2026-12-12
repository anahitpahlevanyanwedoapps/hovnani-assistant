# Ingestion

Content apps (Hovnani, Parenting, School) add documents here: a **post as text**, or a **book or post as a
file**. Two parts, each in its own folder of `backend/app/ingestion/` (which may become its own service later):

- **API** (`api/`): validates the metadata, stores the content as a file, saves a row in the SQLite table
  `documents` with status `received` and answers **202**. Tests: `backend/tests/test_ingestion.py`.
- **Pipeline** (`pipeline/`): a worker turns received documents into chunks and puts them in the Bedrock
  Knowledge Base ([Processing pipeline](#processing-pipeline)).

Documents can be sent again (unchanged), replaced, have their metadata changed, be archived or deleted
([Updating, archiving and deleting](#updating-archiving-and-deleting)).

> **No authentication yet.** Anyone who can reach `/api/ingest/` can add documents. Add per-app API keys
> before real content apps or the internet can reach it.

Unlike the frontend API (`api-contract.md`), keys here are **snake_case**.

## Endpoints

All paths are under `/api` (nginx forwards `/api/` to the backend).

| Method | Path | Body | Success |
|---|---|---|---|
| POST | `/ingest/documents/text` | JSON `{metadata, content, format}`, posts only | `202 {document_id, status: "received", version: 1, result: "created"}`; the exact same document again: `200 … result: "unchanged"` |
| POST | `/ingest/documents/file` | multipart: `metadata` (JSON string) + `file` (PDF, DOCX, XLSX) | as above |
| PUT | `/ingest/documents/text`, `/ingest/documents/file` | same bodies; the document is found by `source_app` + `source_id` | `202 … result: "replaced"` (new content, `version` + 1) or `"updated"` (new metadata only); `200 … "unchanged"` |
| PATCH | `/ingest/documents/{source_app}/{source_id}` | JSON: the metadata fields to change, `null` removes an optional one | `202 … result: "updated"`; `200 … "unchanged"` |
| DELETE | `/ingest/documents/{source_app}/{source_id}` | – | `200 {document_id, status: "deleted", removed_chunks}` |
| POST | `/ingest/documents/{source_app}/{source_id}/archive` | – | `200 … status: "archived", result: "archived"` (or `"unchanged"`) |
| POST | `/ingest/documents/{source_app}/{source_id}/restore` | – | `202 … status: "received", result: "restored"` |
| GET | `/ingest/documents/{source_app}/{source_id}` | – | `200 {document_id, source_app, source_id, source, title, category, file_type, status, version, error, created_at, updated_at, chunk_count}` |
| GET | `/ingest/documents/{source_app}/{source_id}/chunks` | – | `200 {document_id, status, chunks: [{chunk_index, page, section, char_count, text, kb_status, kb_status_reason}]}` |

`202` means the worker has something to do; `200` means it does not.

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
| 409 | `already_exists` | POST with an existing `source_app` + `source_id` but other content or metadata (send it with PUT) |
| 409 | `busy` | PUT, PATCH, DELETE, archive while the worker is processing or uploading the document (seconds): try again |
| 409 | `not_archived` | restore of a document that is not archived |
| 409 | `document_id_taken` | a different `source_id` that slugs to the same `document_id` (`Post 1` / `post-1`) |
| 409 | `duplicate_content` | the same app already sent the exact same content ("Already added as '<title>'") |
| 411 | `length_required` | file upload without `Content-Length` |
| 413 | `too_large` | text longer than `INGEST_MAX_TEXT_CHARS` (default 200 000 characters, counted as sent) or a file over `INGEST_MAX_FILE_MB` (default 20) |
| 415 | `unsupported_file_type` | not PDF/DOCX/XLSX, `.doc`/`.xls`, or content that doesn't match the extension |
| 404 | `not_found` | an unknown document (or another app's `source_id`): GET, PUT, PATCH, DELETE, archive, restore |
| 422 | – | invalid metadata, books on the text endpoint, empty content, empty file; PATCH of `source_app`, `source_id` or `source` (delete and add the document again) |

## Updating, archiving and deleting

| What the app does | What happens |
|---|---|
| sends exactly the same document again (POST or PUT) | `200 "unchanged"`: no new row, nothing processed or embedded, no duplicate. A retry is always safe |
| PUT with new content | the new file is stored as `<document_id>/v<version>/original.<ext>` (the type may change, e.g. PDF → DOCX), the row points to it, `version` + 1, the old file is deleted. Status `received`: the worker chunks it again, reuses unchanged chunks and removes the rest ([Updates and re-embedding](#updates-and-re-embedding)) |
| PUT or PATCH with new metadata | the row changes, status `received`. Title or author are in every chunk's header, so every chunk is embedded again; `url`, `category`, `language`, `published_at` change the chunk metadata (uploaded again, same text); `tags` and the book fields are not in the Knowledge Base yet, so nothing is uploaded |
| DELETE | the row, its chunks and its files go at once; its chunk files are queued and leave the Knowledge Base on the worker's next pass. The `source_id` can be used again |
| archive | its chunk files are queued for removal; the row, file and chunks stay (`GET …/chunks` still shows them). The worker leaves an `archived` document alone. **restore** sends it back to `received` (chunked and uploaded again) |

Every change is a conditional update: if the worker owns the document (`processing`, `uploading`) the answer
is `409 busy`. A change during `ingesting` is fine: the worker finishes a document only if it is still
`ingesting`, so the newer version wins. Duplicate content is still checked against the app's **other**
documents (`409 duplicate_content`).

## Storage

- `INGEST_STORAGE_DIR` (default `data/ingest/`, so `backend/data/ingest/` locally and the mounted `/app/data` volume
  in Docker) holds `<document_id>/original.md|pdf|docx|xlsx`. `documents.file_path` stores the relative key
  (`parenting-book-7/original.pdf`; a replaced document `parenting-book-7/v2/original.docx`), so an S3 provider can use the same keys later (`Storage` interface in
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
| 4. Enrich | A context header on top of every chunk (`Գիրք: <title> — <author>` / `Բաժին: <chapter › section>`, or `Գրառում: <title>` / `Հրապարակված: <date>`), embedded with the text. Metadata per chunk: `collection`, `source_type`, `title`, `author`, `url`, `document_id`, `page`, `section`, `language`, `source_app`, `published_at`, and the labels `age_group`, `topics` ([Labels](#labels)) (strings, [knowledge-contract.md](knowledge-contract.md)). No `chunk_index` or version, so a chunk that only moved keeps the same metadata. A chunk whose exact text (header included) is already in the document is dropped. |
| 5. Upload + ingest | Each chunk = `s3://<INGEST_S3_BUCKET>/<INGEST_S3_PREFIX><collection>/<books\|posts>/<document_id>/<first 16 hex of the chunk's sha256>.md` + `<…>.md.metadata.json`, then `IngestKnowledgeBaseDocuments` (10 per call), **only for chunks that changed** ([Updates](#updates-and-re-embedding)). The worker polls `GetKnowledgeBaseDocuments` until every chunk is `INDEXED` → `ready`. |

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
| `archived` | taken out of search by the API (its chunk files are removed), kept for a restore |
| `failed` | `error` says why: `no_text_layer`, `encrypted_pdf`, `unreadable_*`, `empty_document`, `too_many_chunks`, `kb_upload_failed`, `kb_failed`, `kb_timeout`, `internal_error` |

Throttling or network errors during upload send the document back to `chunked` (`error: retrying: …`) and it is
tried again; AccessDenied / validation errors fail it.

### Labels

While chunking, the pipeline labels every document and chunk with rules in
[`app/knowledge/labels.py`](../backend/app/knowledge/labels.py) (shared with the chat's search; no model call):

| Label | Where | How |
|---|---|---|
| `age_group` | every chunk, and its `.metadata.json` | the one age group the chunk names (`2-year-old`, `6 months old`, `2 տարեկան`, `8 ամսական`, toddler, preschool / մանկապարտեզ, դեռահաս, …), else the document's; a chunk or document naming none, or two, is `all`. Groups: `baby` 0–1, `toddler` 1–3, `preschool` 3–6, `school` 6–12, `teen` 12+ (as the chat's situation analysis) |
| `topics` | the document (`documents.labels`), and every chunk's metadata comma-separated | up to 3 of sleep, feeding, behavior, emotions, screens, health, development, school, family, each with at least 2 keyword hits in title + text |

`GET /ingest/documents/{app}/{id}` shows `labels` (automatic) and `label_overrides`; `…/chunks` shows each
chunk's `age_group`.

**Corrections:** `PATCH /ingest/documents/{app}/{id}` with `{"labels": {"age_group": "toddler", "topics":
["sleep"]}}`. A correction wins over the automatic label, applies to every chunk (age group), and survives
reprocessing; `null` takes it back. Invalid values are 422. The chunks keep their files (same text), only
their metadata is uploaded again.

**Filtering search:** with `RETRIEVE_AGE_FILTER=true` and the child's age group known (the chat's analysis),
search asks for `age_group` in [that group, `all`] on top of the collection filter (`kb.retrieve_filter`).
Nothing found → the same search without it. The trace's `retrieve` span records
`retrieval_filter: {age_group, relaxed}`. **Default false:** documents in the Knowledge Base that did not
come from this pipeline (the old data source) have no `age_group`, so the filter would hide them. Turn it on
once every document comes from the pipeline (`KB_WRITER_PROVIDER=bedrock`), then run the evaluation.

### Updates and re-embedding

Chunk files are named by the **sha256 of their text** (context header + body: exactly what is embedded), not
by their position. When a document is chunked again (its file replaced, its metadata changed, `--reprocess`):

| Chunk | What happens |
|---|---|
| same text, same metadata | keeps its S3 key, `kb_hash` and `kb_status`: **not uploaded or embedded again** |
| same text, different metadata or key (e.g. another category, so another folder) | uploaded again under the new key; the old key is queued for removal |
| new text (a changed paragraph, or every chunk when the title or author changes, since they are in the header) | uploaded and embedded |
| text no longer in the document | queued for removal |

`document_chunks.kb_hash` = sha256 of key + text + metadata sidecar as last uploaded; a chunk is skipped only
when that is unchanged **and** Bedrock reported it `INDEXED`. The pass reports how many chunks were reused
(`ingest: … uploaded 1 changed chunks (3 unchanged, not embedded again)`).

**Removal** (`kb_deletions` table, worker step `remove_obsolete`): queued keys are removed from the index
with `DeleteKnowledgeBaseDocuments`, then from S3 (chunk + `.metadata.json`, so a full sync can't bring them
back), then the row is deleted. Each worker pass removes **before** it uploads, so search does not serve old
and new text side by side for long. A failing removal is retried on every pass (`attempts`, `error` on the row)
and left for a person to check after 20 attempts. A key that is in use again (the same text came back before
its removal ran) is never deleted. With `KB_WRITER_PROVIDER=none` nothing was uploaded, so nothing is removed.

`documents.version` is 1 for a new document (it goes up when the content is replaced).

### Demo: a replaced document changes the answer, a repeated one adds nothing

`cd backend && uv run python eval/demo_document_update.py` (`--fake`: no AWS at all). The ingestion API, the
worker and the chat graph are the real code; the Knowledge Base is an in-memory stand-in
(`FakeKnowledgeWriter.retrieve`: Bedrock Retrieve's result shape, filtered by collection, word overlap
instead of vectors). In-memory database and temp files, so `backend/data` is never touched. The steps: add a
post about naps (4 paragraphs = 4 chunks) and one about screen time, ask "How long should my 2-year-old sleep
during the day, and when should the daytime nap start?", send the naps post again twice, replace it with a
version where one paragraph changed (13:00 → 14:00), ask again, PUT v2 again. The test
`tests/test_document_update_demo.py` runs the same steps offline.

Run with Claude Haiku 4.5 on Bedrock (2026-12-12, [report](../backend/eval/results/2026-12-12_1111_document-update-demo.md)):

| Step | API | Worker: chunked / removed / uploaded / finished | Chunks (rows / searchable) | Sent to embed, total | Version | 13:00 searchable | 14:00 searchable |
|---|---|---|---|---|---|---|---|
| add both documents | 202 created ×2 | 2 / 0 / 2 / 2 | 5 / 5 | 5 | 1 | yes | no |
| send naps v1 again, twice | 200 unchanged ×2 | 0 / 0 / 0 / 0 | 5 / 5 | 5 | 1 | yes | no |
| replace with v2 (PUT) | 202 replaced | 1 / 1 / 1 / 1 | 5 / 5 | **6** (1 re-embedded, 3 reused) | 2 | **no** | yes |
| PUT v2 again | 200 unchanged | 0 / 0 / 0 / 0 | 5 / 5 | 6 | 2 | no | yes |

The answers to the same question: before, "a daytime nap of about **two hours** … start **around 13:00**, right
after lunch [1]"; after, "**one to one and a half hours** … start **no later than 14:00** and wake your child by
15:30 [1]". Sending a document again never adds rows, chunks or embeddings; replacing it leaves exactly one
copy of each paragraph in search and none of the old one.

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
3. Give the backend's instance role `s3:PutObject` + `s3:DeleteObject` on `arn:aws:s3:::<bucket>/chunks/*` and
   `bedrock:IngestKnowledgeBaseDocuments` + `bedrock:GetKnowledgeBaseDocuments` +
   `bedrock:DeleteKnowledgeBaseDocuments` on the Knowledge Base (the delete permissions remove replaced chunks).
4. Set `KB_WRITER_PROVIDER=bedrock`, `INGEST_S3_BUCKET`, `BEDROCK_KB_DATA_SOURCE_ID` (production: the GitHub
   secret `BACKEND_ENV`), then run the evaluation to compare against the current Knowledge Base.

## What comes next

1. Authentication: per-app API keys (`X-API-Key`), with `source_app` taken from the key, not the body.
2. AI steps, if the evaluation shows they help: a one-sentence context per chunk written by a model, auto-tags
   (age group). That is where LangGraph would fit; the steps above stay plain code.
3. An S3 `Storage` provider for the original files, if the backend moves off one instance.
