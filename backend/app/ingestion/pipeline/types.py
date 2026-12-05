"""Data passed between the pipeline steps."""

from dataclasses import dataclass, field


class PipelineError(Exception):
    """A document problem the sender can fix. Stored in documents.error as "<code>: <message>"."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass
class Page:
    number: int  # 1-based
    text: str


@dataclass
class OutlineItem:
    """A PDF bookmark: a chapter or section title and the page it starts on."""

    level: int  # 0 = top level
    title: str
    page: int  # 1-based


@dataclass
class Sheet:
    name: str
    header: list[str]
    rows: list[list[str]]


@dataclass
class Extracted:
    """What a reader produced. Exactly one of pages / markdown / sheets is filled."""

    pages: list[Page] = field(default_factory=list)  # PDF
    outline: list[OutlineItem] = field(default_factory=list)  # PDF bookmarks
    markdown: str = ""  # MD (text posts) and DOCX
    sheets: list[Sheet] = field(default_factory=list)  # XLSX


@dataclass
class Chunk:
    index: int  # 0-based, in reading order
    text: str  # the chunk body (the context header is added by enrich.py)
    page: int | None = None  # page the chunk starts on (PDF only)
    section: str | None = None  # "Chapter 3 › Sleep"


@dataclass
class ChunkSettings:
    max_chars: int
    overlap_chars: int
