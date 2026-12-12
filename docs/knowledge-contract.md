# Knowledge contract (for apps that WRITE to the Knowledge Base)

The Hovnani Assistant answers only from one **Amazon Bedrock Knowledge Base** (Cohere Embed Multilingual v3,
S3 Vectors) built from one S3 bucket. **The chat only reads it.**

The Assistant's own **ingestion pipeline** (`backend/app/ingestion/pipeline/`, see [ingestion.md](ingestion.md))
is the writer: content apps send documents to the Ingestion API, and the pipeline chunks them itself and uploads
**one file per chunk** (under `INGEST_S3_PREFIX`, default `chunks/`) to a data source with chunking strategy
**none**. Any other writer must follow this contract too, or the Assistant will not find or cite the documents
correctly.

## 1. Where files go

```
s3://<bucket>/<collection>/<books|posts>/<file>
s3://<bucket>/<collection>/<books|posts>/<file>.metadata.json
```

Examples:

```
parenting/books/sleep-guide.pdf
parenting/books/sleep-guide.pdf.metadata.json
school/posts/homework-tips.md
school/posts/homework-tips.md.metadata.json
```

- `<collection>` must be a slug that is **enabled** in the Assistant's
  [`backend/app/knowledge/collections.yaml`](../backend/app/knowledge/collections.yaml). Today that's `parenting` and `school`.
- `books` holds books and long documents; `posts` holds articles and blog posts.
- The folder is for people; **the Assistant uses only the metadata** (section 2).

## 2. Metadata sidecar (required for every document)

Next to each document, a file with **the full file name plus `.metadata.json`**:

```json
{
  "metadataAttributes": {
    "collection": "parenting",
    "source_type": "book",
    "title": "Քնի ուղեցույց ծնողների համար",
    "author": "Name Surname",
    "url": "https://hovnani.am/...",
    "document_id": "sleep-guide-2026"
  }
}
```

| Field | Required | Values | Used by the Assistant for |
|---|---|---|---|
| `collection` | **yes** | an enabled slug from `collections.yaml` | **every search is filtered by it**; a document without it is never found |
| `source_type` | **yes** | `post` or `book` | (kept for later; not used in answers yet) |
| `title` | **yes** | human-readable title, any language | the citation chip text (without it the file name is shown) |
| `author` | no | text | shown with the citation |
| `url` | no | `https://…` | the citation chip links to it |
| `document_id` | no | stable id, unique per document | stable citation ids; recommended so re-uploads replace instead of duplicating |
| `page` | no | page number as a string | the citation's page when Bedrock didn't add one (our chunk files are `.md`, so it never does) |
| `age_group` | no | `baby` \| `toddler` \| `preschool` \| `school` \| `teen` \| `all` | which children the passage is about. With `RETRIEVE_AGE_FILTER=true` a search for a child of a known age only finds that group or `all`, so a document **without** it is then never found ([ingestion.md](ingestion.md#labels)) |
| `topics` | no | comma-separated, e.g. `sleep,family` | set by the ingestion pipeline; for review and later filters |
| `section`, `source_app`, `language`, `published_at` | no | strings | set by the ingestion pipeline; kept for review and later use |

Rules:
- Strings only. Keep the sidecar under 10 KB (Bedrock limit).
- Use exactly these key names (lowercase, `snake_case`).
- The page number is added by Bedrock itself for PDFs it parses (`x-amz-bedrock-kb-document-page-number`). For
  pre-chunked files (Markdown chunks from a PDF) set `page` yourself; the Assistant falls back to it.

## 3. Supported files

Plain text (`.txt`), Markdown (`.md`), HTML (`.html`), Word (`.doc`, `.docx`), PDF (`.pdf`), CSV (`.csv`) and
Excel (`.xls`, `.xlsx`), within the Bedrock file size limits.
**Scanned PDFs without a text layer can't be searched.** Run OCR before uploading.

## 4. How to add, update or delete documents

- **One document at a time (preferred for the app):** upload the file and its sidecar to S3, then call the
  Bedrock **direct ingestion** API (`IngestKnowledgeBaseDocuments`) for that document. It's searchable in
  seconds, without re-syncing the whole bucket. Use `DeleteKnowledgeBaseDocuments` to remove one.
- **Many documents / a full rebuild:** upload, then start a data source sync (`StartIngestionJob`).
- **Updating** = upload again under the same S3 key with the same `document_id`, then ingest again.
- After ingesting, check the job or document status for failures. Missing or invalid metadata is the
  most common one.

## 5. How the Assistant uses the knowledge

1. A router picks one collection for the question (or none → "not covered by my sources").
2. It calls `Retrieve` on the Knowledge Base with **`filter: {"equals": {"key": "collection", "value": <slug>}}`**.
   It never searches across collections.
3. Passages scoring below `RETRIEVE_MIN_SCORE` are dropped. If none are left, the user gets "I couldn't find
   this in my sources" (production never answers from the model's own knowledge).
4. The answer cites passages as `[1]`, `[2]`… Each citation shows **title** (+ author) and **page**, and links
  to `url` when it's present.

## 6. Adding a new collection

Both sides must change:
1. The **Assistant** adds the collection to `collections.yaml` (slug, names, router description and examples,
   answer rules, `specialist_kind`, `enabled: true`) and deploys.
2. The **writer app** starts using the new slug in `collection` (and in the folder name).

Documents with a slug the Assistant doesn't know (or has disabled) are stored but never searched.
