"""Step 3: give every chunk a context header and its Knowledge Base metadata.

The header is embedded with the text, so a passage like "at this age..." is still found under the right
book and topic. The metadata (strings only, docs/knowledge-contract.md) is what search filters on and
what citations show.
"""

from dataclasses import dataclass

from app.ingestion.pipeline.types import Chunk
from app.knowledge.labels import ALL_AGES, effective_labels

_LABELS = {
    "hy": {"book": "Գիրք", "post": "Գրառում", "section": "Բաժին", "published": "Հրապարակված"},
    "en": {"book": "Book", "post": "Post", "section": "Section", "published": "Published"},
}
# Bedrock limit for a .metadata.json file is 10 KB; keep every value well below it
_MAX_VALUE_CHARS = 1000


@dataclass(frozen=True)
class DocumentInfo:
    """The document fields the pipeline needs (a plain copy, safe to pass to threads)."""

    pk: object
    document_id: str
    source_app: str
    source_id: str
    source: str  # "book" | "post"
    title: str
    language: str
    category: str
    meta: dict
    file_type: str
    file_path: str
    labels: dict | None = None  # automatic, from the last processing
    label_overrides: dict | None = None  # a person's corrections

    @property
    def effective_labels(self) -> dict:
        return effective_labels(self.labels, self.label_overrides)

    @property
    def author(self) -> str | None:
        return self.meta.get("author")

    @property
    def published_date(self) -> str | None:
        published = self.meta.get("published_at")
        return str(published)[:10] if published else None


def header(doc: DocumentInfo, chunk: Chunk) -> str:
    labels = _LABELS.get(doc.language, _LABELS["en"])
    first = f"{labels[doc.source]}: {doc.title}"
    if doc.author:
        first += f" — {doc.author}"
    lines = [first]
    if chunk.section:
        lines.append(f"{labels['section']}: {chunk.section}")
    if doc.source == "post" and doc.published_date:
        lines.append(f"{labels['published']}: {doc.published_date}")
    return "\n".join(lines)


def chunk_text(doc: DocumentInfo, chunk: Chunk) -> str:
    """Exactly what is uploaded and embedded: header, blank line, chunk body."""
    return f"{header(doc, chunk)}\n\n{chunk.text}"


def kb_metadata(
    doc: DocumentInfo, page: int | None, section: str | None, age_group: str | None = None
) -> dict[str, str]:
    """The metadataAttributes of one chunk (docs/knowledge-contract.md). Strings only, no empty values.

    No chunk_index (nor version): a chunk that only moved, or a document re-uploaded unchanged, keeps the
    same metadata, so it is not uploaded and embedded again. Labels: `age_group` (the chunk's, "all" when
    unknown; search can filter on it) and `topics` (the document's, comma-separated)."""
    values = {
        "collection": doc.category,
        "source_type": doc.source,
        "title": doc.title,
        "author": doc.author,
        "url": doc.meta.get("url"),
        "document_id": doc.document_id,
        "source_app": doc.source_app,
        "language": doc.language,
        "page": str(page) if page is not None else None,
        "section": section,
        "published_at": doc.published_date,
        "age_group": age_group or ALL_AGES,
        "topics": ",".join(doc.effective_labels["topics"]),
    }
    return {k: str(v)[:_MAX_VALUE_CHARS] for k, v in values.items() if v not in (None, "")}


def s3_key(prefix: str, doc: DocumentInfo, content_hash: str) -> str:
    """<prefix><collection>/<books|posts>/<document_id>/<first 16 hex of the chunk's sha256>.md
    (metadata: <key>.metadata.json). Named by content, not position: an unchanged chunk keeps its key
    when the document is replaced, and a changed one gets a new key (the old one is deleted)."""
    return f"{prefix}{doc.category}/{doc.source}s/{doc.document_id}/{content_hash[:16]}.md"
