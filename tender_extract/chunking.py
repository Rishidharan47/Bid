"""Split documents into overlapping page-aligned chunks. Nothing is truncated: every page
appears in at least one chunk, and consecutive chunks share their boundary page so a
requirement that straddles a chunk edge is seen whole at least once."""

from __future__ import annotations

from dataclasses import dataclass

from .pdftext import Document
from .sections import SectionIndex


@dataclass
class Chunk:
    id: str
    doc_index: int
    doc: Document
    pages: list[int]
    text: str

    @property
    def page_range(self) -> str:
        return f"{self.pages[0]}-{self.pages[-1]}" if len(self.pages) > 1 else str(self.pages[0])


def _page_block(doc: Document, sections: SectionIndex, number: int, body: str, part: str = "") -> str:
    page = doc.pages[number - 1]
    start = doc.page_span(number)[0]
    lines = [f"=== PAGE {number}{part} ===",
             f"[section context at top of page: {sections.context_at(start)}]"]
    if page.source == "ocr":
        lines.append(f"[text source: OCR of a scanned page, mean confidence {page.ocr_confidence:.0f}% - "
                     "quote the OCR text exactly as it appears, errors included]")
    if page.source == "blank" or not body.strip():
        lines.append("[blank page - no text]")
    else:
        lines.append(body)
    lines.append(f"=== END PAGE {number}{part} ===")
    return "\n".join(lines)


def _split_long_page(text: str, budget: int) -> list[str]:
    """Split one oversized page on line boundaries, with a few lines of overlap."""
    lines = text.split("\n")
    parts, cur, size = [], [], 0
    for line in lines:
        if cur and size + len(line) + 1 > budget:
            parts.append("\n".join(cur))
            cur = cur[-5:]  # overlap
            size = sum(len(x) + 1 for x in cur)
        cur.append(line)
        size += len(line) + 1
    if cur:
        parts.append("\n".join(cur))
    return parts


def make_chunks(docs: list[Document], sections: list[SectionIndex], budget_chars: int = 40000) -> list[Chunk]:
    chunks: list[Chunk] = []
    for di, (doc, sec) in enumerate(zip(docs, sections)):
        n = 0
        header = f'<document name="{doc.name}" total_pages="{len(doc.pages)}">'
        cur_pages: list[int] = []
        cur_blocks: list[str] = []
        size = 0

        def flush() -> None:
            nonlocal n
            if not cur_pages:
                return
            n += 1
            body = "\n\n".join([header, *cur_blocks, "</document>"])
            chunks.append(Chunk(f"{di + 1}.{n}", di, doc, list(cur_pages), body))

        for page in doc.pages:
            if len(page.text) > budget_chars:
                flush()
                pieces = _split_long_page(page.text, budget_chars)
                for k, piece in enumerate(pieces, 1):
                    cur_pages, cur_blocks = [page.number], [
                        _page_block(doc, sec, page.number, piece, f" (part {k} of {len(pieces)})")]
                    flush()
                cur_pages, cur_blocks, size = [], [], 0
                continue
            block = _page_block(doc, sec, page.number, page.text)
            if cur_pages and size + len(block) > budget_chars:
                flush()
                # overlap: carry the last page into the next chunk
                cur_pages, cur_blocks = cur_pages[-1:], cur_blocks[-1:]
                size = len(cur_blocks[0])
            cur_pages.append(page.number)
            cur_blocks.append(block)
            size += len(block)
        # avoid emitting a chunk that is only the overlap page already sent
        if cur_pages and not (chunks and chunks[-1].doc_index == di and cur_pages == chunks[-1].pages[-1:]
                              and len(cur_pages) == 1 and n > 0):
            flush()
    return chunks
