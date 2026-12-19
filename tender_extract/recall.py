"""Deterministic recall safety net.

Every sentence in the pack containing mandatory or limit language is found by keyword
scan. Sentences not overlapped by any extracted item are sent back to the model in a
second, sentence-by-sentence triage pass. Each one ends up either included (quoted
from the source sentence itself) or excluded with a stated reason that is listed in
the report's audit appendix, so nothing keyword-bearing disappears without a trace.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .pdftext import Document

MANDATORY_RE = re.compile(
    r"\b(?:shall|must|mandatory|required|minimum|essential|obliged|pass\s*/\s*fail|pass or fail|"
    r"will (?:be|result in)\s+(?:the\s+)?(?:rejected|rejection|excluded|exclusion|disqualified|disqualification|"
    r"deemed (?:non[- ]?compliant|invalid))|"
    r"reject(?:ed|ion)?|disqualif\w*|exclu(?:de|ded|sion)|non[- ]?complian\w*|"
    r"will not be (?:considered|evaluated|accepted|scored|opened)|not be accepted|at least|"
    r"no (?:less|fewer) than|not less than|need to|needs to|is a condition)\b",
    re.IGNORECASE,
)
LIMIT_RE = re.compile(
    r"(?:\b(?:maximum|max\.|not (?:to )?exceed|no more than|word (?:limit|count)|character (?:limit|count)|"
    r"page limit|font|point size|line spacing|single[- ]spaced|margins?|file (?:size|format|type)|"
    r"pdf format|arial|calibri|verdana)\b|\b\d[\d,]*\s*(?:words?|characters?|pages?|sides?(?: of a4)?|mb)\b|"
    r"\b\d{1,2}\s?(?:pt|point)\b)",
    re.IGNORECASE,
)

_BREAK_LINE = re.compile(
    r"^\s*(?:[\u2022\u25cf\u25aa\u25e6\u25a0\u25a1\u25ba\u25b6\u27a2*\-\u2013]\s|\(?[a-z]{1,2}\)\s|\(?[ivx]{1,5}\)\s|"
    r"\d{1,2}(?:\.\d{1,3})*(?:\s?\([a-z0-9]{1,3}\))?\.?\s)",
    re.IGNORECASE,
)
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[\"'\u201c\u2018(]?[A-Z0-9])")
_ABBREV_END = re.compile(r"\b(?:e\.g|i\.e|etc|no|nos|para|paras|cl|ref|incl|approx|min|max|vs|st|Ltd|Co|Dr|Mr|Mrs|Ms)\.$",
                         re.IGNORECASE)
MAX_SEG = 600


@dataclass(eq=False)  # identity hashing: used as dict keys
class Segment:
    doc_index: int
    start: int
    end: int
    text: str
    page: int
    triggers: list[str]


def _split_blocks(text: str) -> list[tuple[int, int]]:
    blocks, pos, cur_start = [], 0, None
    prev_line = ""
    for line in text.split("\n"):
        line_start, line_end = pos, pos + len(line)
        pos = line_end + 1
        if not line.strip():
            if cur_start is not None:
                blocks.append((cur_start, line_start - 1))
                cur_start = None
            prev_line = ""
            continue
        if cur_start is not None and (_BREAK_LINE.match(line) or prev_line.rstrip().endswith(":")):
            blocks.append((cur_start, line_start - 1))
            cur_start = None
        if cur_start is None:
            cur_start = line_start
        prev_line = line
    if cur_start is not None:
        blocks.append((cur_start, len(text)))
    return blocks


def _split_sentences(text: str, start: int, end: int) -> list[tuple[int, int]]:
    block = text[start:end]
    out, s = [], 0
    for m in _SENT_SPLIT.finditer(block):
        if _ABBREV_END.search(block[s:m.start()]):
            continue
        out.append((start + s, start + m.start()))
        s = m.end()
    out.append((start + s, end))
    final = []
    for a, b in out:
        if b - a <= MAX_SEG:
            final.append((a, b))
            continue
        # very long run-on (tables, lists without punctuation): split on line breaks
        cur = a
        for m in re.finditer(r"\n", text[a:b]):
            nl = a + m.start()
            if nl - cur >= MAX_SEG // 2:
                final.append((cur, nl))
                cur = nl + 1
        final.append((cur, b))
    return final


def segment_document(doc: Document, doc_index: int) -> list[Segment]:
    segs = []
    for bs, be in _split_blocks(doc.text):
        for s, e in _split_sentences(doc.text, bs, be):
            raw = doc.text[s:e]
            lead = len(raw) - len(raw.lstrip())
            s, e = s + lead, s + len(raw.rstrip())
            if e <= s:
                continue
            text = doc.text[s:e]
            if len(text.split()) < 2:
                continue
            triggers = sorted({m.group(0).lower() for m in MANDATORY_RE.finditer(text)} |
                              {m.group(0).lower() for m in LIMIT_RE.finditer(text)})
            segs.append(Segment(doc_index, s, e, text, doc.page_at(s), triggers))
    return segs


def trigger_segments(docs: list[Document]) -> list[Segment]:
    out = []
    for i, d in enumerate(docs):
        out.extend(s for s in segment_document(d, i) if s.triggers)
    return out


def is_covered(seg: Segment, spans: dict[int, list[tuple[int, int]]]) -> bool:
    for a, b in spans.get(seg.doc_index, []):
        if a < seg.end and seg.start < b:
            return True
    return False


def context_window(doc: Document, start: int, end: int, before: int = 400, after: int = 300) -> tuple[str, str]:
    pre = doc.text[max(0, start - before):start]
    post = doc.text[end:end + after]
    if start - before > 0:
        pre = "..." + pre.split(" ", 1)[-1]
    if end + after < len(doc.text):
        post = post.rsplit(" ", 1)[0] + "..."
    return pre.strip(), post.strip()
