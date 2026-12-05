"""Posts: short, without real structure. A post that fits is ONE chunk; a longer one is cut at paragraphs."""

from app.ingestion.pipeline.chunkers.common import join_pages, normalize, page_at, reflow_pdf_lines, split
from app.ingestion.pipeline.types import Chunk, ChunkSettings, Extracted, Page, PipelineError


def chunk_post(extracted: Extracted, cfg: ChunkSettings) -> list[Chunk]:
    if extracted.pages:  # a post sent as a PDF
        pages = [Page(p.number, normalize(reflow_pdf_lines(p.text))) for p in extracted.pages]
        text, starts = join_pages(pages)
    else:
        text, starts = normalize(extracted.markdown), []
    if not text:
        raise PipelineError("empty_document", "No text was found in the post")
    return [
        Chunk(index=i, text=piece, page=page_at(starts, start))
        for i, (start, piece) in enumerate(split(text, cfg))
    ]
