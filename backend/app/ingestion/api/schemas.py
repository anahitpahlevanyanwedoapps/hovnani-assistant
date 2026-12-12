"""Ingestion API bodies. Metadata is a discriminated union on "source" (book | post)."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    TypeAdapter,
    ValidationInfo,
    field_validator,
)
from slugify import slugify

from app.ingestion.apps import allowed_categories, known_apps
from app.knowledge.labels import AGE_GROUP_VALUES, MAX_TOPICS, TOPICS

Language = Literal["hy", "en"]
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Isbn = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]
Edition = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]


def slug_source_id(source_id: str) -> str:
    """Lowercase ASCII slug of a source_id (Armenian is transliterated), at most 100 chars."""
    return slugify(source_id, max_length=100)


def make_document_id(source_app: str, source_id: str) -> str:
    """Build "<source_app>-<slug(source_id)>", e.g. ("parenting", "Post 42") -> "parenting-post-42"."""
    return f"{source_app}-{slug_source_id(source_id)}"


class _CommonMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # field order matters: `category` is checked against `source_app`, which must be validated first
    source_app: str = Field(description="The content app sending the document: hovnani | parenting | school")
    source_id: str = Field(min_length=1, max_length=100, description="The app's own id for this document")
    title: ShortText
    language: Language
    category: str = Field(min_length=1, max_length=40, description="A category allowed for source_app")
    url: HttpUrl | None = None  # http/https only
    tags: list[Tag] = Field(default_factory=list, max_length=8)

    @field_validator("source_app")
    @classmethod
    def _known_app(cls, value: str) -> str:
        if value not in known_apps():
            raise ValueError(f"unknown app; one of: {', '.join(known_apps())}")
        return value

    @field_validator("source_id")
    @classmethod
    def _sluggable(cls, value: str) -> str:
        if not slug_source_id(value):
            raise ValueError("must contain at least one letter or digit")
        return value

    @field_validator("category")
    @classmethod
    def _allowed_category(cls, value: str, info: ValidationInfo) -> str:
        source_app = info.data.get("source_app")
        if source_app is None:  # source_app itself is invalid; that error is reported already
            return value
        allowed = allowed_categories(source_app)
        if value not in allowed:
            hint = f"one of: {', '.join(sorted(allowed))}" if allowed else "no categories are enabled for it"
            raise ValueError(f"category {value!r} is not allowed for app {source_app!r} ({hint})")
        return value

    @property
    def document_id(self) -> str:
        return make_document_id(self.source_app, self.source_id)

    def type_specific(self) -> dict:
        """Fields without a column of their own in `documents`, JSON-ready (the `metadata` column)."""
        columns = {"source_app", "source_id", "source", "title", "language", "category"}
        return self.model_dump(mode="json", exclude=columns, exclude_none=True)


class BookMetadata(_CommonMetadata):
    source: Literal["book"]
    author: ShortText
    publisher: ShortText | None = None
    year: int | None = Field(default=None, ge=1, le=2100)
    isbn: Isbn | None = None
    edition: Edition | None = None


class PostMetadata(_CommonMetadata):
    source: Literal["post"]
    published_at: datetime
    author: ShortText | None = None


DocumentMetadata = Annotated[BookMetadata | PostMetadata, Field(discriminator="source")]
metadata_adapter: TypeAdapter[BookMetadata | PostMetadata] = TypeAdapter(DocumentMetadata)


class TextDocumentIn(BaseModel):
    """POST /ingest/documents/text. metadata.source must be "post" (checked in the router, 422)."""

    model_config = ConfigDict(extra="forbid")

    metadata: DocumentMetadata
    content: str
    format: Literal["text", "markdown", "html"]


Result = Literal["created", "replaced", "updated", "unchanged", "archived", "restored"]


class DocumentAccepted(BaseModel):
    """The answer to every change. `result`: created (new document), replaced (new content, version + 1),
    updated (new metadata), unchanged (nothing to do), archived, restored."""

    document_id: str
    status: str
    version: int
    result: Result


class DocumentDeleted(BaseModel):
    document_id: str
    status: Literal["deleted"] = "deleted"
    # chunk files queued for removal from the Knowledge Base (0 if they were never uploaded)
    removed_chunks: int


class LabelCorrection(BaseModel):
    """PATCH {"labels": {...}}: a person's corrections of the automatic labels. A field sent as null
    removes that correction (the automatic label counts again); a field left out stays as it is."""

    model_config = ConfigDict(extra="forbid")

    age_group: str | None = Field(default=None, description=f"one of {', '.join(AGE_GROUP_VALUES)}")
    topics: list[str] | None = Field(default=None, max_length=MAX_TOPICS, description=", ".join(TOPICS))

    @field_validator("age_group")
    @classmethod
    def _known_age_group(cls, value: str | None) -> str | None:
        if value is not None and value not in AGE_GROUP_VALUES:
            raise ValueError(f"one of: {', '.join(AGE_GROUP_VALUES)}")
        return value

    @field_validator("topics")
    @classmethod
    def _known_topics(cls, value: list[str] | None) -> list[str] | None:
        unknown = [t for t in value or [] if t not in TOPICS]
        if unknown:
            raise ValueError(f"unknown topics {unknown}; one of: {', '.join(TOPICS)}")
        return list(dict.fromkeys(value)) if value is not None else None


class DocumentStatusOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    document_id: str
    source_app: str
    source_id: str
    source: str
    title: str
    category: str
    file_type: str
    status: str
    version: int
    # automatic labels ({"age_group", "topics"}, null until processed) and a person's corrections (they win)
    labels: dict | None = None
    label_overrides: dict | None = None
    error: str | None
    created_at: datetime
    updated_at: datetime
    chunk_count: int = 0


class ChunkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    chunk_index: int
    page: int | None
    section: str | None
    age_group: str | None
    char_count: int
    text: str  # exactly what is (or will be) uploaded: context header + chunk body
    kb_status: str | None
    kb_status_reason: str | None


class DocumentChunksOut(BaseModel):
    document_id: str
    status: str
    chunks: list[ChunkOut]
