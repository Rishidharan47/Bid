"""Decide whether a document a requirement refers to is actually in the pack.

Deterministic and deliberately conservative: a reference counts as resolved only when
the pack visibly contains that document (a file name, a title on a first page, or a
heading line naming it). Anything else is "unresolved", and the requirement is listed
under Unresolved references instead of being interpreted. A false "unresolved" is the
safe direction: the requirement is still shown, just flagged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .pdftext import Document

_TYPES = {
    "annex": "annex", "annexe": "annex", "appendix": "appendix", "appendices": "appendix",
    "schedule": "schedule", "attachment": "attachment", "volume": "volume", "vol": "volume",
    "part": "part", "lot": "lot", "form": "form", "exhibit": "exhibit", "enclosure": "enclosure",
    "document": "document", "doc": "document", "section": "section",
}
REF_RE = re.compile(
    r"\b(annexe?|appendix|appendices|schedule|attachment|volume|vol\.?|part|lot|form|exhibit|enclosure|"
    r"document|doc\.?|section)\s*(?:no\.?\s*|number\s*)?([A-Z]{1,2}\d{0,2}|\d{1,3}(?:\.\d{1,3})?|[IVX]{1,5})\b",
    re.IGNORECASE,
)
_STOP = {"the", "a", "an", "of", "and", "or", "to", "for", "in", "on", "s", "with", "tender", "pack",
         "document", "documents", "doc", "this", "our", "your", "relevant", "attached", "accompanying"}


_TRAILING_STOP = re.compile(
    r"\b(?:the|of|and|or|to|for|a|an|in|with|be|will|is|are|that|by|as|on|at|which|from|this|these)$", re.I)


def _heading_like(line: str) -> bool:
    """A title/heading line rather than a sentence that merely starts with "Volume 5 ..."."""
    t = line.strip()
    if not t or len(t) > 120 or len(t.split()) > 14:
        return False
    if t[-1] in ".,;:":
        return False
    if _TRAILING_STOP.search(t):
        return False
    return not re.search(r"\b(?:see|refer|refers|per|in accordance|set out|sets out|includes|will|must|shall)\b",
                         t, re.I)


def _tokens(s: str) -> set[str]:
    toks = re.findall(r"[a-z0-9]+", s.lower())
    return {t[:-1] if len(t) > 3 and t.endswith("s") else t for t in toks if t not in _STOP}


def _pairs(s: str) -> set[tuple[str, str]]:
    out = set()
    for kw, ident in REF_RE.findall(s):
        kw = _TYPES.get(kw.lower().rstrip("."), kw.lower())
        out.add((kw, ident.upper()))
    return out


@dataclass
class PackIndex:
    pairs: set[tuple[str, str]] = field(default_factory=set)
    titles: list[set[str]] = field(default_factory=list)  # token sets of names/titles/headings

    @classmethod
    def build(cls, docs: list[Document]) -> "PackIndex":
        idx = cls()
        for d in docs:
            stem = re.sub(r"[_\-]+", " ", d.path.stem)
            idx.pairs |= _pairs(stem)
            idx.titles.append(_tokens(stem))
            for p_i, page in enumerate(d.pages):
                lines = page.text.split("\n")
                for j, line in enumerate(lines):
                    line_s = line.strip()
                    if not line_s or len(line_s) > 120:
                        continue
                    if not _heading_like(line_s):
                        continue
                    m = REF_RE.match(line_s)
                    if m:
                        idx.pairs |= _pairs(line_s[: m.end()])
                        idx.titles.append(_tokens(line_s))
                    elif p_i == 0 and j < 20:  # title area of a document's first page
                        idx.titles.append(_tokens(line_s))
        idx.titles = [t for t in idx.titles if t]
        return idx

    def resolves(self, ref: str) -> bool:
        pairs = _pairs(ref)
        if pairs:
            # every typed identifier in the reference must exist in the pack
            if not pairs <= self.pairs:
                return False
            return True
        toks = _tokens(ref)
        if not toks:
            return False
        # all words of the reference must appear in one title/heading/file name
        return any(toks <= t for t in self.titles)
