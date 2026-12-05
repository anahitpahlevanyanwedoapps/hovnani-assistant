"""Step 1: read a stored file into text. The reader is chosen by file type only.

    pdf  -> pages (pypdf, one text per page, so chunks know their page) + bookmarks as the outline
    docx -> Markdown (python-docx; Word heading styles become #, ##, ...; tables become Markdown tables)
    xlsx -> sheets (openpyxl; first non-empty row = header)
    md   -> as is (text posts were converted to Markdown when they were received)

Blocking (CPU and disk): run it in a thread.
"""

import logging
import unicodedata
from pathlib import Path

import docx
import openpyxl
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.ingestion.models import FileType
from app.ingestion.pipeline.types import Extracted, OutlineItem, Page, PipelineError, Sheet

log = logging.getLogger(__name__)

# a page with less text than this counts as "no text" (scanned image, blank page)
MIN_PAGE_CHARS = 30
# below this share of pages with text, the PDF is treated as scanned
MIN_TEXT_PAGE_SHARE = 0.5


def extract(path: Path, file_type: FileType) -> Extracted:
    readers = {
        FileType.MD: _read_md,
        FileType.PDF: _read_pdf,
        FileType.DOCX: _read_docx,
        FileType.XLSX: _read_xlsx,
    }
    return readers[FileType(file_type)](path)


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _read_md(path: Path) -> Extracted:
    return Extracted(markdown=_nfc(path.read_text(encoding="utf-8")))


# ---------- PDF ----------


def _read_pdf(path: Path) -> Extracted:
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise PipelineError("encrypted_pdf", "The PDF is password-protected; send it without a password")
        pages = [
            Page(number=i + 1, text=_nfc(page.extract_text() or "")) for i, page in enumerate(reader.pages)
        ]
    except PdfReadError as exc:
        raise PipelineError("unreadable_pdf", f"The PDF could not be read ({type(exc).__name__})") from None
    if not pages:
        raise PipelineError("empty_document", "The PDF has no pages")
    with_text = sum(1 for p in pages if len(p.text.strip()) >= MIN_PAGE_CHARS)
    if with_text / len(pages) < MIN_TEXT_PAGE_SHARE:
        raise PipelineError(
            "no_text_layer",
            f"Only {with_text} of {len(pages)} pages have text: this looks like a scanned PDF. "
            "Run OCR on it and send it again",
        )
    return Extracted(pages=pages, outline=_pdf_outline(reader))


def _pdf_outline(reader: PdfReader) -> list[OutlineItem]:
    """Bookmarks (chapter titles + start pages), flattened in reading order. [] when there are none."""
    items: list[OutlineItem] = []

    def walk(nodes, level: int) -> None:
        for node in nodes:
            if isinstance(node, list):  # children of the previous item
                walk(node, level + 1)
                continue
            try:
                page = reader.get_destination_page_number(node)
            except Exception:  # a broken bookmark: skip it
                log.debug("ingest: skipping a broken PDF bookmark")
                continue
            title = " ".join(_nfc(str(node.title or "")).split())
            if title and page is not None and page >= 0:
                items.append(OutlineItem(level=level, title=title, page=page + 1))

    try:
        walk(reader.outline, 0)
    except Exception:  # a broken outline must not stop the document
        log.warning("ingest: could not read the PDF outline; continuing without chapters")
        return []
    return sorted(items, key=lambda i: i.page)


# ---------- DOCX ----------


def _read_docx(path: Path) -> Extracted:
    try:
        document = docx.Document(str(path))
    except Exception as exc:  # python-docx raises many kinds of errors
        raise PipelineError("unreadable_docx", f"The DOCX could not be read ({type(exc).__name__})") from None
    blocks: list[str] = []
    for item in document.iter_inner_content():
        if isinstance(item, Paragraph):
            line = _docx_paragraph(item)
        elif isinstance(item, Table):
            line = _markdown_table([[cell.text for cell in row.cells] for row in item.rows])
        else:
            continue
        if line:
            blocks.append(line)
    return Extracted(markdown=_nfc("\n\n".join(blocks)))


def _docx_paragraph(paragraph: Paragraph) -> str:
    text = " ".join(paragraph.text.split())
    if not text:
        return ""
    style = (paragraph.style.name if paragraph.style is not None else "") or ""
    if style == "Title":
        return f"# {text}"
    if style.startswith("Heading "):
        level = style.removeprefix("Heading ").strip()
        if level.isdigit():
            return f"{'#' * min(int(level), 6)} {text}"
    if style.startswith("List"):
        return f"- {text}"
    return text


def _markdown_table(rows: list[list[str]]) -> str:
    rows = [[" ".join(c.split()).replace("|", "\\|") for c in row] for row in rows]
    rows = [row for row in rows if any(row)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)


# ---------- XLSX ----------


def _cell(value) -> str:
    if value is None:
        return ""
    return _nfc(" ".join(str(value).split()))


def _read_xlsx(path: Path) -> Extracted:
    try:
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise PipelineError("unreadable_xlsx", f"The XLSX could not be read ({type(exc).__name__})") from None
    sheets: list[Sheet] = []
    try:
        for ws in workbook.worksheets:
            rows = [[_cell(v) for v in row] for row in ws.iter_rows(values_only=True)]
            rows = [r for r in rows if any(r)]
            if not rows:
                continue
            width = max(len(r) for r in rows)
            rows = [r + [""] * (width - len(r)) for r in rows]
            # drop columns that are empty in every row
            keep = [i for i in range(width) if any(r[i] for r in rows)]
            rows = [[r[i] for i in keep] for r in rows]
            sheets.append(Sheet(name=_nfc(ws.title), header=rows[0], rows=rows[1:]))
    finally:
        workbook.close()
    return Extracted(sheets=sheets)
