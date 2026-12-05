"""Spreadsheets (XLSX, book or post): rows grouped into Markdown tables, the header row repeated in every
chunk so each chunk can be read on its own. A row is never cut in half (an over-long row is its own chunk)."""

from app.ingestion.pipeline.types import Chunk, ChunkSettings, Extracted, PipelineError


def _row(cells: list[str]) -> str:
    return "| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |"


def chunk_table(extracted: Extracted, cfg: ChunkSettings) -> list[Chunk]:
    chunks: list[Chunk] = []
    for sheet in extracted.sheets:
        head = _row(sheet.header) + "\n|" + "---|" * len(sheet.header)
        rows = sheet.rows or [[""] * len(sheet.header)]
        current: list[str] = []
        size = len(head)
        for cells in rows:
            line = _row(cells)
            if current and size + 1 + len(line) > cfg.max_chars:
                chunks.append(Chunk(index=0, text="\n".join([head, *current]), section=sheet.name))
                current, size = [], len(head)
            current.append(line)
            size += 1 + len(line)
        chunks.append(Chunk(index=0, text="\n".join([head, *current]), section=sheet.name))
    if not chunks:
        raise PipelineError("empty_document", "The spreadsheet has no data")
    for i, chunk in enumerate(chunks):
        chunk.index = i
    return chunks
