"""Heuristic section tracking.

Used for two things: a "[section context]" hint at the top of every page sent to the
model (a requirement's heading is often on an earlier page than the requirement), and a
fallback section label when the model returns none. Labels found here are hints only;
they are marked "(inferred)" in the report.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass

from .pdftext import Document

_KW = r"(?:Section|Part|Annex|Annexe|Appendix|Schedule|Volume|Attachment|Lot|Clause|Chapter|Question)"
KEYWORD_HEADING = re.compile(
    rf"^\s*(?P<kw>{_KW})\s+(?P<id>[A-Z]{{1,2}}\d{{0,2}}|\d{{1,3}}(?:\.\d{{1,3}})*|[IVX]{{1,5}})\b"
    r"(?P<rest>[^\n]{0,110})$",
    re.IGNORECASE,
)
# "3.2.1 Insurance", "4. SELECTION CRITERIA", "1.1(p) Details of ..."
NUMBERED = re.compile(
    r"^\s*(?P<num>\d{1,2}(?:\.\d{1,3}){0,4}(?:\s?\([a-z0-9]{1,3}\))?)\.?\s+(?P<title>\S[^\n]*)$"
)
# Things that look numbered but are not section labels.
_NOT_LABEL = re.compile(
    r"^\s*\d{1,2}(?:\.\d+)?\s*(?:%|per\s?cent|pm\b|am\b|days?|weeks?|months?|years?|hours?|£|mm\b|m\b|x\b|"
    r"jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", re.I)
_PAGE_FOOTER = re.compile(r"^\s*(?:page\s+)?\d+\s*(?:of\s+\d+)?\s*$", re.I)


@dataclass
class Label:
    offset: int
    label: str
    title: str
    is_heading: bool


def _is_heading_title(title: str) -> bool:
    t = title.strip()
    if not t or len(t) > 90 or len(t.split()) > 12:
        return False
    if t[-1] in ".;,":
        return False
    if re.search(r"\d+\s+\d+\s*$", t):  # table row: "Housing 12 8 4"
        return False
    if re.search(r"\b(?:the|of|and|or|to|for|a|an|in|with|be|will|is|are|that|by)$", t, re.I):
        return False  # a sentence wrapped onto the next line, not a title
    return t[0].isupper() or t[0].isdigit() or t[0] == "("


class SectionIndex:
    def __init__(self, doc: Document):
        self.doc = doc
        self.labels: list[Label] = []
        pos = 0
        for line in doc.text.split("\n"):
            stripped = line.strip()
            if stripped and not _PAGE_FOOTER.match(stripped):
                m = KEYWORD_HEADING.match(line)
                if m:
                    lbl = f"{m.group('kw').title()} {m.group('id')}"
                    rest = m.group("rest").strip(" :.-\u2013\u2014")
                    self.labels.append(Label(pos, lbl, rest, not rest or _is_heading_title(rest)))
                else:
                    m = NUMBERED.match(line)
                    if m and not _NOT_LABEL.match(line):
                        num = m.group("num").replace(" ", "")
                        title = m.group("title").strip()
                        # labels must be followed by words, not more numbers (table rows, dates);
                        # bare "1" / "12" numbering only counts when it introduces a heading
                        if not re.match(r"[A-Za-z(\"'\u2018\u201c]", title) or not re.search(r"[A-Za-z]{3}", title):
                            pass
                        elif "." in num or "(" in num or _is_heading_title(title):
                            self.labels.append(Label(pos, num, title, _is_heading_title(title)))
            pos += len(line) + 1
        self._offsets = [lb.offset for lb in self.labels]

    def _before(self, offset: int, heading_only: bool) -> Label | None:
        i = bisect.bisect_right(self._offsets, offset) - 1
        while i >= 0:
            lb = self.labels[i]
            if not heading_only or lb.is_heading:
                return lb
            i -= 1
        return None

    def context_at(self, offset: int) -> str:
        """Human-readable hint of the section in force at `offset`."""
        parts = []
        head = self._before(offset, heading_only=True)
        if head:
            parts.append(f'heading "{head.label} {head.title}"'.replace("  ", " ").strip())
        para = self._before(offset, heading_only=False)
        if para and para is not head:
            parts.append(f'last numbered item "{para.label}"')
        return "; ".join(parts) if parts else "none detected"

    def label_at(self, offset: int) -> str:
        lb = self._before(offset, heading_only=False)
        return lb.label if lb else ""
