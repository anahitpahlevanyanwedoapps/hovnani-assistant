"""Books: long and structured. First clean up (book-only), then split along chapters/sections, and only
then cut long sections into pieces. A chunk never crosses a section boundary.

    PDF  -> drop repeated page headers/footers, page numbers and table-of-contents pages; reflow lines;
            sections from the PDF bookmarks (none -> the whole book is one section); every chunk keeps the
            page it starts on.
    DOCX -> sections from the Word headings (#, ##, ###); table-of-contents sections are dropped.
"""

import re
from collections import Counter

from langchain_text_splitters import MarkdownHeaderTextSplitter

from app.ingestion.pipeline.chunkers.common import join_pages, normalize, page_at, reflow_pdf_lines, split
from app.ingestion.pipeline.types import Chunk, ChunkSettings, Extracted, OutlineItem, Page, PipelineError

SECTION_SEPARATOR = " › "
MAX_SECTION_DEPTH = 3
# a line repeated at the top or bottom of at least this share of pages is a running header/footer
REPEATED_LINE_SHARE = 0.5
_PAGE_NUMBER = re.compile(
    r"^(?:[-–—]?\s*\d{1,4}\s*[-–—]?|page\s+\d+(?:\s+of\s+\d+)?|էջ\s*\d+)$", re.IGNORECASE
)
# "Chapter 3 ........ 45" / "Գլուխ 3   45"
_TOC_LINE = re.compile(r"(?:\.{3,}|…+|\s{2,}|\t)\s*\d{1,4}$|\s\d{1,4}$")
_TOC_TITLES = {"contents", "table of contents", "բովանդակություն", "բովանդակութիւն"}


def chunk_book(extracted: Extracted, cfg: ChunkSettings) -> list[Chunk]:
    if extracted.pages:
        chunks = _chunk_pdf_book(extracted.pages, extracted.outline, cfg)
    else:
        chunks = _chunk_markdown_book(extracted.markdown, cfg)
    if not chunks:
        raise PipelineError("empty_document", "No text was found in the book")
    for i, chunk in enumerate(chunks):
        chunk.index = i
    return chunks


# ---------- clean-up (books only) ----------


def _edge_lines(page: Page) -> list[str]:
    lines = [line.strip() for line in page.text.split("\n") if line.strip()]
    return lines[:2] + lines[-2:]


def _strip_running_lines(pages: list[Page]) -> list[Page]:
    """Remove running headers/footers (the same line at a page edge on many pages) and bare page numbers."""
    counts = Counter(line for page in pages for line in set(_edge_lines(page)))
    repeated = {
        line for line, n in counts.items() if len(pages) >= 4 and n / len(pages) >= REPEATED_LINE_SHARE
    }
    cleaned = []
    for page in pages:
        lines = page.text.split("\n")
        edge = set(_edge_lines(page))
        kept = [
            line
            for line in lines
            if not (line.strip() in edge and (line.strip() in repeated or _PAGE_NUMBER.match(line.strip())))
        ]
        cleaned.append(Page(page.number, "\n".join(kept)))
    return cleaned


def looks_like_toc(text: str) -> bool:
    """A table of contents: a "Contents" title, or most lines end with a page number."""
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    if not lines:
        return False
    if lines[0].lower().strip("#: ") in _TOC_TITLES:
        return True
    toc_lines = sum(1 for line in lines if _TOC_LINE.search(line))
    return len(lines) >= 5 and toc_lines / len(lines) >= 0.6


# ---------- PDF books ----------


def _sections_from_outline(outline: list[OutlineItem], last_page: int) -> list[tuple[str | None, int, int]]:
    """(section path, first page, last page) for every bookmark, in order. Pages before the first
    bookmark (title page, foreword...) are one unnamed section."""
    items = [i for i in outline if i.level < MAX_SECTION_DEPTH and 1 <= i.page <= last_page]
    if not items:
        return [(None, 1, last_page)]
    sections: list[tuple[str | None, int, int]] = []
    if items[0].page > 1:
        sections.append((None, 1, items[0].page - 1))
    path: list[str] = []
    for n, item in enumerate(items):
        path = path[: item.level] + [item.title]
        next_page = items[n + 1].page if n + 1 < len(items) else last_page + 1
        # several bookmarks on one page: the text goes to the last (deepest) of them
        if next_page == item.page and n + 1 < len(items):
            continue
        sections.append((SECTION_SEPARATOR.join(path), item.page, max(item.page, next_page - 1)))
    return sections


def _chunk_pdf_book(pages: list[Page], outline: list[OutlineItem], cfg: ChunkSettings) -> list[Chunk]:
    pages = _strip_running_lines(pages)
    pages = [p for p in pages if not looks_like_toc(p.text)]
    pages = [Page(p.number, normalize(reflow_pdf_lines(p.text))) for p in pages]
    by_number = {p.number: p for p in pages}
    last_page = max((p.number for p in pages), default=0)
    chunks: list[Chunk] = []
    for section, first, last in _sections_from_outline(outline, last_page):
        section_pages = [by_number[n] for n in range(first, last + 1) if n in by_number]
        text, starts = join_pages(section_pages)
        for start, piece in split(text, cfg):
            chunks.append(Chunk(index=0, text=piece, page=page_at(starts, start), section=section))
    return chunks


# ---------- DOCX (Markdown) books ----------

_HEADERS = [("#", "h1"), ("##", "h2"), ("###", "h3")]


def _chunk_markdown_book(markdown: str, cfg: ChunkSettings) -> list[Chunk]:
    text = normalize(markdown)
    if not text:
        return []
    sections = MarkdownHeaderTextSplitter(headers_to_split_on=_HEADERS, strip_headers=True).split_text(text)
    chunks: list[Chunk] = []
    for doc in sections:
        path = [doc.metadata[key] for _, key in _HEADERS if doc.metadata.get(key)]
        body = normalize(doc.page_content)  # the splitter joins lines with Markdown line breaks
        title = path[-1] if path else ""
        if not body or looks_like_toc(f"{title}\n{body}"):
            continue
        section = SECTION_SEPARATOR.join(path) or None
        for _, piece in split(body, cfg):
            chunks.append(Chunk(index=0, text=piece, section=section))
    return chunks
