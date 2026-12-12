"""Ingestion tables (registered in app/models/__init__.py):

documents        one row per document a content app added (its original file is in storage)
document_chunks  the chunks the pipeline made from it, as uploaded to the Knowledge Base
kb_deletions     chunk files that must leave the Knowledge Base (replaced, moved or deleted documents)
"""

import uuid
from datetime import UTC, datetime
from enum import StrEnum

from fastapi_users_db_sqlalchemy.generics import GUID, TIMESTAMPAware
from sqlalchemy import JSON, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


def _now() -> datetime:
    return datetime.now(UTC)


class DocumentStatus(StrEnum):
    """Stored as plain text (no DB constraint), so new statuses need no migration.

    received -> processing -> chunked -> uploading -> ingesting -> ready
    any step can end in failed (documents.error says why). "chunked" is final while KB_WRITER_PROVIDER=none.
    A replace or metadata change sends the document back to received; archive takes it out of search.
    """

    RECEIVED = "received"  # stored by the API, waiting for the worker
    PROCESSING = "processing"  # extracting + chunking
    CHUNKED = "chunked"  # chunks saved in document_chunks (reviewable), waiting for upload
    UPLOADING = "uploading"  # writing chunk files + metadata to S3, then asking Bedrock to index them
    INGESTING = "ingesting"  # Bedrock is indexing; the worker polls each chunk's status
    READY = "ready"  # every chunk is indexed and searchable
    FAILED = "failed"
    ARCHIVED = "archived"  # out of search (its chunk files are removed), kept for a restore


# the worker owns a document in these statuses: the API answers 409 "busy" instead of changing it
BUSY_STATUSES = (DocumentStatus.PROCESSING.value, DocumentStatus.UPLOADING.value)


class FileType(StrEnum):
    MD = "md"
    PDF = "pdf"
    DOCX = "docx"
    XLSX = "xlsx"


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("document_id", name="uq_documents_document_id"),
        UniqueConstraint("source_app", "source_id", name="uq_documents_source_app_source_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID, primary_key=True, default=uuid.uuid4)
    # "<source_app>-<slug(source_id)>"; also the storage folder and (later) the Knowledge Base document_id
    document_id: Mapped[str] = mapped_column(String(120), nullable=False)
    source_app: Mapped[str] = mapped_column(String(40), nullable=False)
    source_id: Mapped[str] = mapped_column(String(100), nullable=False)
    source: Mapped[str] = mapped_column(String(8), nullable=False)  # "book" | "post"
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    language: Mapped[str] = mapped_column(String(2), nullable=False)  # "hy" | "en"
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    # type-specific fields (author, publisher, year, isbn, edition, published_at, url, tags);
    # attribute `meta` because `metadata` is reserved by SQLAlchemy; the column is still called "metadata"
    meta: Mapped[dict] = mapped_column("metadata", JSON, nullable=False, default=dict)
    # storage key, "<document_id>/original.<ext>" (relative to the storage root)
    file_path: Mapped[str] = mapped_column(String(200), nullable=False)
    file_type: Mapped[str] = mapped_column(String(8), nullable=False)  # FileType
    # None for text posts
    original_filename: Mapped[str | None] = mapped_column(String(255))
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    # sha256 hex of the stored file
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # 1 for the first upload, +1 each time the content is replaced
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    # automatic labels from the last processing, {"age_group": ..., "topics": [...]} (app/knowledge/labels.py)
    labels: Mapped[dict | None] = mapped_column(JSON)
    # a person's corrections (PATCH {"labels": ...}): they win over `labels` and survive reprocessing
    label_overrides: Mapped[dict | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=DocumentStatus.RECEIVED.value)
    # set when a later processing step fails (never document text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMPAware(timezone=True), nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMPAware(timezone=True), nullable=False, default=_now, onupdate=_now
    )

    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="DocumentChunk.chunk_index",
    )


class DocumentChunk(Base):
    """One chunk of a document, as it is (or will be) uploaded to the Knowledge Base.
    Re-chunking a document replaces all its rows, but a chunk whose text is unchanged keeps its upload state
    (s3_key, kb_hash, kb_status), so it is not uploaded and embedded again. Deleting the document deletes
    them (ON DELETE CASCADE); their files in the Knowledge Base go through kb_deletions."""

    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("document_pk", "chunk_index", name="uq_document_chunks_document_index"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID, primary_key=True, default=uuid.uuid4)
    document_pk: Mapped[uuid.UUID] = mapped_column(
        GUID, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)  # 0-based, reading order
    # exactly what is uploaded: context header + chunk body
    text: Mapped[str] = mapped_column(Text, nullable=False)
    page: Mapped[int | None] = mapped_column(Integer)  # page the chunk starts on (PDF only)
    section: Mapped[str | None] = mapped_column(String(500))  # "Chapter 3 › Sleep"
    # which children the chunk is about: baby | toddler | preschool | school | teen | all (search can filter)
    age_group: Mapped[str | None] = mapped_column(String(20))
    char_count: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)  # sha256 of `text`
    # set when uploaded: the S3 key of the chunk file (its metadata is <key>.metadata.json)
    s3_key: Mapped[str | None] = mapped_column(String(500))
    # sha256 of what was last uploaded (key + text + metadata): equal and INDEXED = nothing to upload again
    kb_hash: Mapped[str | None] = mapped_column(String(64))
    # Bedrock's document status (INDEXED, FAILED, ...) and its reason, from the last poll
    kb_status: Mapped[str | None] = mapped_column(String(40))
    kb_status_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMPAware(timezone=True), nullable=False, default=_now)

    document: Mapped[Document] = relationship(back_populates="chunks")


class KbDeletion(Base):
    """A chunk file to remove from the Knowledge Base and S3: its text is no longer in the document
    (replaced), its key changed (another category), or its document was deleted or archived. The worker
    removes it and then this row. No foreign key, so it outlives a deleted document."""

    __tablename__ = "kb_deletions"
    __table_args__ = (UniqueConstraint("s3_key", name="uq_kb_deletions_s3_key"),)

    id: Mapped[uuid.UUID] = mapped_column(GUID, primary_key=True, default=uuid.uuid4)
    s3_key: Mapped[str] = mapped_column(String(500), nullable=False)
    document_id: Mapped[str] = mapped_column(String(120), nullable=False)  # for logs and review only
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text)  # last failure, never document text
    created_at: Mapped[datetime] = mapped_column(TIMESTAMPAware(timezone=True), nullable=False, default=_now)
