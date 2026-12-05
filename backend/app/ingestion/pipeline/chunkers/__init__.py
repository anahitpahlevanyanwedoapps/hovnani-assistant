"""Step 2: choose how to chunk, by what the document is (book or post) and its shape (table or text).

Add a new kind of document = write a chunker (Extracted, ChunkSettings) -> list[Chunk] and add it here.
"""

from collections.abc import Callable

from app.ingestion.models import FileType
from app.ingestion.pipeline.chunkers.book import chunk_book
from app.ingestion.pipeline.chunkers.post import chunk_post
from app.ingestion.pipeline.chunkers.table import chunk_table
from app.ingestion.pipeline.types import Chunk, ChunkSettings, Extracted

Chunker = Callable[[Extracted, ChunkSettings], list[Chunk]]

CHUNKERS: dict[tuple[str, FileType], Chunker] = {
    ("post", FileType.MD): chunk_post,
    ("post", FileType.PDF): chunk_post,
    ("post", FileType.DOCX): chunk_post,
    ("post", FileType.XLSX): chunk_table,
    ("book", FileType.PDF): chunk_book,
    ("book", FileType.DOCX): chunk_book,
    ("book", FileType.XLSX): chunk_table,
    # not sent by the API today (books come as files), kept so every pair has a chunker
    ("book", FileType.MD): chunk_book,
}


def choose_chunker(source: str, file_type: str) -> Chunker:
    return CHUNKERS[(source, FileType(file_type))]


__all__ = ["CHUNKERS", "Chunker", "choose_chunker"]
