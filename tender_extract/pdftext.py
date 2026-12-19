"""PDF text extraction: pdfplumber for the text layer, tesseract OCR for scanned pages.

Every page of every document is kept (blank pages included) so that page numbers in
the report always match the physical page numbers of the PDF (1-based).
"""

from __future__ import annotations

import bisect
import hashlib
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber

log = logging.getLogger(__name__)

PAGE_SEPARATOR = "\n\n"

# A page with fewer meaningful characters than this in its text layer, plus an image
# covering a decent part of the page, is treated as scanned.
MIN_TEXT_CHARS = 200
MIN_IMAGE_COVERAGE = 0.25
# Pages whose text layer is mostly "(cid:NN)" glyph codes are unreadable: OCR them.
CID_RE = re.compile(r"\(cid:\d+\)")


@dataclass
class Page:
    number: int  # 1-based physical page number in the PDF
    text: str
    source: str  # "text" | "ocr" | "blank"
    ocr_confidence: float | None = None  # mean word confidence (0-100) when source == "ocr"
    note: str = ""


@dataclass
class Document:
    path: Path
    name: str
    pages: list[Page]
    sha256: str
    text: str = field(init=False)
    page_starts: list[int] = field(init=False)

    def __post_init__(self) -> None:
        starts, parts, pos = [], [], 0
        for i, page in enumerate(self.pages):
            if i:
                parts.append(PAGE_SEPARATOR)
                pos += len(PAGE_SEPARATOR)
            starts.append(pos)
            parts.append(page.text)
            pos += len(page.text)
        self.text = "".join(parts)
        self.page_starts = starts

    def page_at(self, offset: int) -> int:
        """Physical page number (1-based) containing character offset `offset`."""
        idx = bisect.bisect_right(self.page_starts, offset) - 1
        return self.pages[max(idx, 0)].number

    def page_span(self, number: int) -> tuple[int, int]:
        i = number - 1
        start = self.page_starts[i]
        return start, start + len(self.pages[i].text)

    @property
    def ocr_pages(self) -> list[int]:
        return [p.number for p in self.pages if p.source == "ocr"]


def _image_coverage(page) -> float:
    area = float(page.width * page.height) or 1.0
    covered = 0.0
    for im in page.images:
        x0, x1 = max(im["x0"], 0), min(im["x1"], page.width)
        top, bottom = max(im["top"], 0), min(im["bottom"], page.height)
        if x1 > x0 and bottom > top:
            covered += (x1 - x0) * (bottom - top)
    return min(covered / area, 1.0)


def _meaningful_len(text: str) -> int:
    return len(re.sub(r"\s", "", CID_RE.sub("", text)))


def _ocr_page(page, lang: str, resolution: int = 300) -> tuple[str, float]:
    import pytesseract

    image = page.to_image(resolution=resolution).original
    data = pytesseract.image_to_data(image, lang=lang, output_type=pytesseract.Output.DICT)
    lines: dict[tuple[int, int, int], list[str]] = {}
    order: list[tuple[int, int, int]] = []
    confs: list[float] = []
    for i, word in enumerate(data["text"]):
        word = (word or "").strip()
        if not word:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        if key not in lines:
            lines[key] = []
            order.append(key)
        lines[key].append(word)
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            conf = -1
        if conf >= 0:
            confs.append(conf)
    out: list[str] = []
    prev_par = None
    for key in order:
        par = key[:2]
        if prev_par is not None and par != prev_par:
            out.append("")  # blank line between paragraphs
        out.append(" ".join(lines[key]))
        prev_par = par
    mean_conf = sum(confs) / len(confs) if confs else 0.0
    return "\n".join(out).strip(), mean_conf


def load_document(path: Path, ocr: str = "auto", ocr_lang: str = "eng") -> Document:
    """Extract every page of `path`. `ocr` is "auto", "always" or "never"."""
    path = Path(path)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    pages: list[Page] = []
    with pdfplumber.open(path) as pdf:
        total = len(pdf.pages)
        for i, pg in enumerate(pdf.pages):
            number = i + 1
            try:
                text = pg.extract_text(x_tolerance=1.5, y_tolerance=3) or ""
            except Exception as exc:  # malformed page content streams do happen
                log.warning("%s p.%d: text extraction failed (%s); will try OCR", path.name, number, exc)
                text = ""
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            n = _meaningful_len(text)
            cid_heavy = len(CID_RE.findall(text)) * 6 > max(len(text), 1) * 0.2
            coverage = _image_coverage(pg) if pg.images else 0.0

            want_ocr = False
            if ocr == "always":
                want_ocr = True
            elif ocr == "auto":
                want_ocr = (
                    cid_heavy
                    or (n < MIN_TEXT_CHARS and coverage >= MIN_IMAGE_COVERAGE)
                    or (n < 20 and bool(pg.images))
                    # a full-page image with only a thin text layer (e.g. typed header on a scan)
                    or (coverage >= 0.5 and n < 1500)
                )

            page = Page(number=number, text=text, source="text" if n else "blank")
            if want_ocr:
                try:
                    ocr_text, conf = _ocr_page(pg, ocr_lang)
                except Exception as exc:
                    log.error("%s p.%d: OCR failed: %s", path.name, number, exc)
                    page.note = f"OCR failed: {exc}"
                else:
                    ocr_n = _meaningful_len(ocr_text)
                    # Use OCR only when it recovers materially more text than the text layer
                    # (letterhead backgrounds behind real text must not replace good text).
                    if ocr == "always" or cid_heavy or ocr_n > 1.3 * n + 100:
                        page = Page(number=number, text=ocr_text, source="ocr" if ocr_n else "blank",
                                    ocr_confidence=conf)
                        log.info("%s p.%d: OCR used (%d chars, mean confidence %.0f%%)",
                                 path.name, number, ocr_n, conf)
            pages.append(page)
            if number % 25 == 0:
                log.info("%s: extracted %d/%d pages", path.name, number, total)
    return Document(path=path, name=path.name, pages=pages, sha256=sha)
