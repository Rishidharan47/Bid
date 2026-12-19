"""Anchor model-supplied quotes to exact spans of the source text.

The model is asked to copy quotes verbatim, but the report never trusts that copy:
each quote is located in the extracted page text and the text printed in the report is
the *source* span (whitespace collapsed), so it is verbatim by construction. A quote
that cannot be located is not reported as a requirement.

Matching tiers, strictest first:
  exact      - identical after typographic normalisation (curly quotes, dashes, ligatures,
               whitespace runs)
  loose      - identical after also dropping whitespace, hyphens and bullet glyphs and
               ignoring case (handles line-break hyphenation and lost spaces)
  ellipsis   - quote contained "..." : first and last parts anchored in order nearby,
               and the whole contiguous source passage between them is used
  fuzzy      - >= FUZZY_MIN similarity to a contiguous source passage on the stated page
               or its neighbours (handles OCR noise and tiny copying slips); the source
               passage is what gets printed
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from rapidfuzz import fuzz

from .pdftext import Document

FUZZY_MIN = 92.0
FUZZY_MIN_LEN = 30  # loose chars; shorter quotes must match exactly/loosely

_SUBS = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'", "`": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2033": '"',
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-",
    "\u2212": "-", "\u00a0": " ", "\u2007": " ", "\u202f": " ", "\t": " ",
    "\u2026": "...",
}
_DROP = {"\u00ad", "\u200b", "\u200c", "\u200d", "\ufeff"}
_BULLETS = set("•●▪◦■□▫◆◇►▶➢✓✔·*")
_LOOSE_DROP = {"-", "'", '"'} | _BULLETS


def _norm_char(ch: str) -> str:
    if ch in _DROP:
        return ""
    if ch in _SUBS:
        return _SUBS[ch]
    if ch.isspace():
        return " "
    out = unicodedata.normalize("NFKC", ch)
    return "".join(_SUBS.get(c, c) for c in out)


def normalize_with_map(text: str, loose: bool = False) -> tuple[str, list[int]]:
    """Normalised text plus, for each output char, the index of the source char."""
    out: list[str] = []
    idx: list[int] = []
    prev_space = True
    for i, ch in enumerate(text):
        for c in _norm_char(ch):
            if c == " ":
                if loose or prev_space:
                    continue
                out.append(" ")
                idx.append(i)
                prev_space = True
                continue
            if loose:
                if c in _LOOSE_DROP:
                    continue
                c = c.lower()
            out.append(c)
            idx.append(i)
            prev_space = False
    if out and out[-1] == " ":
        out.pop()
        idx.pop()
    return "".join(out), idx


def normalize(text: str, loose: bool = False) -> str:
    return normalize_with_map(text, loose)[0]


def display_quote(raw: str) -> str:
    """How a source span is printed: verbatim characters, line breaks shown as spaces."""
    return re.sub(r"\s+", " ", raw).strip()


@dataclass
class Anchor:
    start: int  # offsets into Document.text
    end: int
    method: str  # exact | loose | ellipsis | fuzzy
    score: float = 100.0


class DocIndex:
    def __init__(self, doc: Document):
        self.doc = doc
        self.std, self.std_map = normalize_with_map(doc.text)
        self.loose, self.loose_map = normalize_with_map(doc.text, loose=True)

    # -- helpers -------------------------------------------------------------
    def _orig_span(self, mapping: list[int], s: int, e: int) -> tuple[int, int]:
        return mapping[s], mapping[e - 1] + 1

    def _norm_range_for_pages(self, mapping: list[int], first: int, last: int) -> tuple[int, int]:
        import bisect

        first = max(first, 1)
        last = min(last, len(self.doc.pages))
        o_start = self.doc.page_span(first)[0]
        o_end = self.doc.page_span(last)[1]
        return bisect.bisect_left(mapping, o_start), bisect.bisect_left(mapping, o_end)

    def _closest(self, starts: list[tuple[int, int]], page_hint: int | None) -> tuple[int, int]:
        if page_hint is None or len(starts) == 1:
            return starts[0]
        return min(starts, key=lambda se: abs(self.doc.page_at(se[0]) - page_hint))

    @staticmethod
    def _find_all(hay: str, needle: str) -> list[int]:
        out, i = [], hay.find(needle)
        while i != -1:
            out.append(i)
            i = hay.find(needle, i + 1)
        return out

    # -- tiers ----------------------------------------------------------------
    def _exactish(self, quote: str, page_hint: int | None) -> Anchor | None:
        q = normalize(quote)
        if q:
            hits = [self._orig_span(self.std_map, s, s + len(q)) for s in self._find_all(self.std, q)]
            if hits:
                s, e = self._closest(hits, page_hint)
                return Anchor(s, e, "exact")
        ql = normalize(quote, loose=True)
        if len(ql) >= 8:
            hits = [self._orig_span(self.loose_map, s, s + len(ql)) for s in self._find_all(self.loose, ql)]
            if hits:
                s, e = self._closest(hits, page_hint)
                return Anchor(s, e, "loose")
        return None

    def _ellipsis(self, quote: str, page_hint: int | None) -> Anchor | None:
        parts = [p.strip() for p in re.split(r"\.\.\.|\u2026|\[\s*\.+\s*\]", quote) if p.strip()]
        if len(parts) < 2:
            return None
        first = self._exactish(parts[0], page_hint)
        if not first:
            return None
        last_q = normalize(parts[-1], loose=True)
        if len(last_q) < 3:
            return None
        # last part must follow the first within a short distance
        lo = self.loose_map
        import bisect

        s_norm = bisect.bisect_left(lo, first.end)
        window = self.loose[s_norm : s_norm + max(3 * len(normalize(quote, loose=True)), 400)]
        j = window.find(last_q)
        if j == -1:
            return None
        e_orig = lo[s_norm + j + len(last_q) - 1] + 1
        return Anchor(first.start, e_orig, "ellipsis")

    def _fuzzy(self, quote: str, page_hint: int | None) -> Anchor | None:
        ql = normalize(quote, loose=True)
        if len(ql) < FUZZY_MIN_LEN:
            return None
        whole = (1, len(self.doc.pages))
        ranges = [whole] if page_hint is None else [(page_hint - 1, page_hint + 1), whole]
        best: Anchor | None = None
        for first, last in ranges:
            if best is not None:
                break  # found near the stated page; don't look further away
            a, b = self._norm_range_for_pages(self.loose_map, first, last)
            hay = self.loose[a:b]
            if not hay:
                continue
            res = fuzz.partial_ratio_alignment(ql, hay, score_cutoff=FUZZY_MIN)
            if res is None:
                continue
            ds, de = a + res.dest_start, a + res.dest_end
            if de <= ds:
                continue
            s, e = self._orig_span(self.loose_map, ds, de)
            s, e = self._expand_to_words(s, e)
            # keep closing punctuation the model's quote ends with (alignment drops it)
            tail = quote.rstrip()[-1:]
            while e < len(self.doc.text) and tail and not tail.isalnum() and self.doc.text[e] == tail:
                e += 1
            cand = Anchor(s, e, "fuzzy", res.score)
            if best is None or cand.score > best.score:
                best = cand
        return best

    def _expand_to_words(self, s: int, e: int) -> tuple[int, int]:
        t = self.doc.text
        while s > 0 and t[s - 1].isalnum():
            s -= 1
        while e < len(t) and t[e].isalnum():
            e += 1
        return s, e

    # -- public ---------------------------------------------------------------
    def find(self, quote: str, page_hint: int | None = None) -> Anchor | None:
        quote = (quote or "").strip().strip('"').strip("\u201c\u201d").strip()
        if not quote:
            return None
        return (
            self._exactish(quote, page_hint)
            or self._ellipsis(quote, page_hint)
            or self._fuzzy(quote, page_hint)
        )

    def span_text(self, start: int, end: int) -> str:
        return display_quote(self.doc.text[start:end])

    def pages_of(self, start: int, end: int) -> tuple[int, int]:
        return self.doc.page_at(start), self.doc.page_at(max(end - 1, start))
