"""Helpers shared by the chunkers: text clean-up, page joining, and the size-capped splitter."""

import bisect
import re
import statistics
import unicodedata

from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.ingestion.pipeline.types import ChunkSettings, Page

# where to cut a long text, best first: paragraph, line, Armenian full stop (։), sentence end, clause, word
SEPARATORS = ["\n\n", "\n", "։ ", ". ", "! ", "? ", "; ", ", ", " ", ""]

_SENTENCE_END = tuple('.!?։:;»"”)')
_HYPHENS = ("-", "֊", "\u00ad")  # hyphen, Armenian hyphen, soft hyphen


def normalize(text: str) -> str:
    """NFC, unified line ends and spaces, no trailing spaces, at most one blank line in a row."""
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ").replace("\t", " ")
    text = re.sub(r"[ ]{2,}", " ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def reflow_pdf_lines(text: str) -> str:
    """PDF text has a line break at the end of every printed line. Join lines back into paragraphs:
    a word hyphenated at the line end is joined, and a short line that ends a sentence ends a paragraph."""
    lines = [line.strip() for line in text.split("\n")]
    lengths = [len(line) for line in lines if line]
    if not lengths:
        return ""
    typical = statistics.median(lengths)
    paragraphs: list[list[str]] = []
    current: list[str] = []
    prev = ""
    for line in lines:
        if not line:
            if current:
                paragraphs.append(current)
                current = []
            continue
        if current and prev.endswith(_HYPHENS) and line[:1].isalpha():
            current[-1] = current[-1].rstrip("".join(_HYPHENS)) + line
            prev = line
            continue
        if current and prev.endswith(_SENTENCE_END) and len(prev) < 0.8 * typical:
            paragraphs.append(current)
            current = []
        current.append(line)
        prev = line
    if current:
        paragraphs.append(current)
    return "\n\n".join(" ".join(p) for p in paragraphs)


def join_pages(pages: list[Page]) -> tuple[str, list[tuple[int, int]]]:
    """All page texts as one text, plus (start offset, page number) for every page, to find a chunk's page."""
    parts: list[str] = []
    starts: list[tuple[int, int]] = []
    offset = 0
    for page in pages:
        text = page.text.strip()
        if not text:
            continue
        if parts:
            parts.append("\n\n")
            offset += 2
        starts.append((offset, page.number))
        parts.append(text)
        offset += len(text)
    return "".join(parts), starts


def page_at(starts: list[tuple[int, int]], offset: int) -> int | None:
    if not starts:
        return None
    i = bisect.bisect_right([s for s, _ in starts], offset) - 1
    return starts[max(i, 0)][1]


def split(text: str, cfg: ChunkSettings) -> list[tuple[int, str]]:
    """Cut text into pieces of at most cfg.max_chars, preferring paragraph, then sentence, then word
    boundaries, with cfg.overlap_chars of overlap. Returns (start offset in text, piece)."""
    text = text.strip()
    if not text:
        return []
    if len(text) <= cfg.max_chars:
        return [(0, text)]
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=cfg.max_chars,
        chunk_overlap=min(cfg.overlap_chars, cfg.max_chars // 2),
        separators=SEPARATORS,
        keep_separator="end",
        add_start_index=True,
        strip_whitespace=True,
    )
    return [
        (int(d.metadata.get("start_index", 0)), d.page_content)
        for d in splitter.create_documents([text])
        if d.page_content.strip()
    ]
