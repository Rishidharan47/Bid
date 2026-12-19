"""End-to-end orchestration."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from rapidfuzz import fuzz

from . import prompts
from .anchor import DocIndex
from .checks import numbers_missing_from_quote, same_numbers
from .chunking import Chunk, make_chunks
from .llm import ClaudeJSON, LLMError, OutputTruncated, validate_item
from .pdftext import Document, load_document
from .recall import Segment, context_window, is_covered, trigger_segments
from .refs import PackIndex
from .sections import SectionIndex

log = logging.getLogger(__name__)

TRIAGE_BATCH = 25


@dataclass
class Item:
    requirement: str
    category: str
    kind: str
    section: str
    signal: str
    basis: str
    referenced_documents: list[str]
    doc_index: int
    doc_name: str
    start: int
    end: int
    page_start: int
    page_end: int
    quote: str
    match: str
    origin: str
    section_inferred: bool = False
    ocr: bool = False
    flags: list[str] = field(default_factory=list)
    unresolved_refs: list[str] = field(default_factory=list)
    id: str = ""

    @property
    def pages(self) -> str:
        return str(self.page_start) if self.page_start == self.page_end else f"{self.page_start}-{self.page_end}"


@dataclass
class Unverified:
    """A model item whose quote could not be found in the source text. Not reported as a
    requirement (no verbatim quote); listed for manual checking."""
    requirement: str
    doc_name: str
    stated_page: int | None
    section: str
    origin: str
    reason: str


@dataclass
class Excluded:
    doc_name: str
    page: int
    sentence: str
    reason: str


@dataclass
class Result:
    docs: list[Document]
    chunks: list[Chunk]
    items: list[Item] = field(default_factory=list)
    unverified: list[Unverified] = field(default_factory=list)
    excluded: list[Excluded] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    trigger_total: int = 0
    trigger_uncovered: int = 0
    recall_included: int = 0
    recall_enabled: bool = True
    dropped_duplicates: int = 0
    model: str = ""
    effort: str = ""
    usage: dict = field(default_factory=dict)
    dry_run: bool = False

    @property
    def complete(self) -> bool:
        return not self.failures


class Pipeline:
    def __init__(self, llm: ClaudeJSON | None, chunk_chars: int = 40000, workers: int = 4,
                 recall_check: bool = True, ocr: str = "auto", ocr_lang: str = "eng"):
        self.llm = llm
        self.chunk_chars = chunk_chars
        self.workers = workers
        self.recall_check = recall_check
        self.ocr = ocr
        self.ocr_lang = ocr_lang

    # ------------------------------------------------------------------ load
    def load(self, paths: list[Path]) -> list[Document]:
        docs = []
        for p in paths:
            log.info("Reading %s", p)
            docs.append(load_document(Path(p), ocr=self.ocr, ocr_lang=self.ocr_lang))
            d = docs[-1]
            log.info("%s: %d pages, %d OCR'd, %d blank", d.name, len(d.pages), len(d.ocr_pages),
                     sum(1 for pg in d.pages if pg.source == "blank"))
        return docs

    # ------------------------------------------------------------------ run
    def run(self, paths: list[Path], dry_run: bool = False) -> Result:
        docs = self.load(paths)
        sections = [SectionIndex(d) for d in docs]
        anchors = [DocIndex(d) for d in docs]
        chunks = make_chunks(docs, sections, self.chunk_chars)
        res = Result(docs=docs, chunks=chunks, recall_enabled=self.recall_check, dry_run=dry_run)
        log.info("%d chunk(s) to process", len(chunks))
        triggers = trigger_segments(docs)
        res.trigger_total = len(triggers)
        if dry_run or self.llm is None:
            res.trigger_uncovered = len(triggers)
            return res
        res.model, res.effort = self.llm.model, self.llm.effort

        # Pass 1: extraction per chunk
        raw: list[tuple[Chunk, dict, str]] = []
        with ThreadPoolExecutor(self.workers) as pool:
            for chunk, items, err in pool.map(self._extract_chunk, chunks):
                if err:
                    res.failures.append(err)
                for it, origin in items:
                    raw.append((chunk, it, origin))
        log.info("Pass 1 returned %d candidate item(s)", len(raw))

        items: list[Item] = []
        for chunk, it, origin in raw:
            problems = validate_item(it)
            if problems:
                res.unverified.append(Unverified(str(it.get("requirement", "")), chunk.doc.name, it.get("page"),
                                                 str(it.get("section", "")), origin,
                                                 "malformed item: " + ", ".join(problems)))
                continue
            page_hint = it.get("page") if isinstance(it.get("page"), int) else None
            if page_hint is not None and not (1 <= page_hint <= len(chunk.doc.pages)):
                page_hint = None
            anchor = anchors[chunk.doc_index].find(it["quote"], page_hint)
            if anchor is None:
                res.unverified.append(Unverified(it["requirement"], chunk.doc.name, it.get("page"),
                                                 it["section"], origin, "quote not found in the source text"))
                continue
            items.append(self._make_item(it, chunk.doc_index, docs, anchors, sections, anchor.start, anchor.end,
                                         anchor.method if anchor.method != "fuzzy" else f"fuzzy {anchor.score:.0f}%",
                                         origin, page_hint))

        items, dropped = dedupe(items)
        res.dropped_duplicates = dropped
        res.unverified = [u for u in res.unverified if not _unverified_covered(u, items)]

        # Pass 2: recall check over keyword-bearing sentences nobody quoted
        if self.recall_check:
            spans: dict[int, list[tuple[int, int]]] = {}
            for it in items:
                spans.setdefault(it.doc_index, []).append((it.start, it.end))
            uncovered = [s for s in triggers if not is_covered(s, spans)]
            res.trigger_uncovered = len(uncovered)
            log.info("Recall check: %d of %d keyword sentences not covered by pass 1; triaging",
                     len(uncovered), len(triggers))
            new_items = self._triage(uncovered, docs, anchors, sections, res)
            res.recall_included = len(new_items)
            items.extend(new_items)
            res.unverified = [u for u in res.unverified
                              if u.origin == "recall check" or not _unverified_covered(u, items)]

        # Reference resolution
        pack = PackIndex.build(docs)
        for it in items:
            it.unresolved_refs = [r for r in it.referenced_documents if r.strip() and not pack.resolves(r)]

        res.items = order_items(items)
        res.usage = {"api_calls": self.llm.usage.calls, "cached_calls": self.llm.usage.cached_calls,
                     "input_tokens": self.llm.usage.input_tokens, "output_tokens": self.llm.usage.output_tokens,
                     "cache_read_tokens": self.llm.usage.cache_read_tokens}
        return res

    # ------------------------------------------------------------------ pass 1
    def _extract_chunk(self, chunk: Chunk) -> tuple[Chunk, list[tuple[dict, str]], str | None]:
        try:
            return chunk, self._extract_text(chunk, chunk.text, chunk.page_range, depth=0), None
        except LLMError as exc:
            log.error("Chunk %s (pages %s) FAILED: %s", chunk.id, chunk.page_range, exc)
            return chunk, [], f"{chunk.doc.name} pages {chunk.page_range} (chunk {chunk.id}): {exc}"

    def _extract_text(self, chunk: Chunk, text: str, page_range: str, depth: int) -> list[tuple[dict, str]]:
        label = f"chunk {chunk.id} pages {page_range}"
        log.info("Extracting %s from %s", label, chunk.doc.name)
        try:
            data = self.llm.call(prompts.EXTRACT_SYSTEM,
                                 prompts.extract_user_message(text, chunk.id, page_range),
                                 prompts.EXTRACT_SCHEMA, label)
        except OutputTruncated:
            if depth >= 4:
                raise
            halves = _split_chunk_text(text)
            if halves is None:
                raise
            log.warning("%s: output truncated; splitting in two and retrying", label)
            out = []
            for k, h in enumerate(halves, 1):
                out.extend(self._extract_text(chunk, h, f"{page_range} (part {k})", depth + 1))
            return out
        items = data.get("items")
        if not isinstance(items, list):
            raise LLMError(f"{label}: response has no 'items' list")
        return [(it, f"extraction, chunk {chunk.id}") for it in items if isinstance(it, dict)]

    # ------------------------------------------------------------------ pass 2
    def _triage(self, segs: list[Segment], docs, anchors, sections, res: Result) -> list[Item]:
        batches = [segs[i:i + TRIAGE_BATCH] for i in range(0, len(segs), TRIAGE_BATCH)]
        out: list[Item] = []

        def run_batch(batch: list[Segment]) -> tuple[list[Segment], dict | None, str | None]:
            ids = {f"C{n}": s for n, s in enumerate(batch, 1)}
            blocks = []
            for cid, s in ids.items():
                d = docs[s.doc_index]
                pre, post = context_window(d, s.start, s.end)
                blocks.append(
                    f'<candidate id="{cid}" document="{d.name}" page="{s.page}" '
                    f'section_context="{sections[s.doc_index].context_at(s.start)}">\n'
                    f"<before>{pre}</before>\n<sentence>{s.text}</sentence>\n<after>{post}</after>\n</candidate>")
            try:
                data = self.llm.call(prompts.TRIAGE_SYSTEM, prompts.triage_user_message("\n\n".join(blocks)),
                                     prompts.TRIAGE_SCHEMA, f"recall triage ({len(batch)} candidates)")
            except LLMError as exc:
                return batch, None, str(exc)
            decided = {}
            for dcs in data.get("decisions", []):
                if isinstance(dcs, dict) and dcs.get("id") in ids:
                    decided[ids[dcs["id"]]] = dcs
            return batch, {"ids": ids, "decided": decided}, None

        pending = batches
        for attempt in range(2):
            retry: list[Segment] = []
            with ThreadPoolExecutor(self.workers) as pool:
                for batch, data, err in pool.map(run_batch, pending):
                    if err:
                        if attempt == 0:
                            retry.extend(batch)
                        else:
                            res.failures.append(f"recall triage of {len(batch)} candidate sentence(s): {err}")
                            for s in batch:
                                res.unverified.append(Unverified(s.text, docs[s.doc_index].name, s.page, "",
                                                                 "recall check", "triage call failed - "
                                                                 "check this sentence manually"))
                        continue
                    for s in batch:
                        dcs = data["decided"].get(s)
                        if dcs is None:
                            if attempt == 0:
                                retry.append(s)
                            else:
                                res.unverified.append(Unverified(s.text, docs[s.doc_index].name, s.page, "",
                                                                 "recall check", "model gave no decision - "
                                                                 "check this sentence manually"))
                            continue
                        if dcs.get("include") is True and not validate_item(dcs, need_quote=False):
                            out.append(self._make_item(dcs, s.doc_index, docs, anchors, sections, s.start, s.end,
                                                       "keyword sentence", "recall check", s.page))
                        elif dcs.get("include") is True:
                            res.unverified.append(Unverified(s.text, docs[s.doc_index].name, s.page, "",
                                                             "recall check", "included but malformed: " +
                                                             ", ".join(validate_item(dcs, need_quote=False))))
                        else:
                            res.excluded.append(Excluded(docs[s.doc_index].name, s.page, " ".join(s.text.split()),
                                                         str(dcs.get("reason", "")).strip() or "no reason given"))
            if not retry:
                break
            pending = [retry[i:i + 10] for i in range(0, len(retry), 10)]
        return out

    # ------------------------------------------------------------------ helpers
    def _make_item(self, it: dict, doc_index: int, docs, anchors, sections, start: int, end: int, match: str,
                   origin: str, page_hint) -> Item:
        doc = docs[doc_index]
        idx: DocIndex = anchors[doc_index]
        p0, p1 = idx.pages_of(start, end)
        quote = idx.span_text(start, end)
        section = str(it.get("section", "")).strip()
        inferred = False
        if not section:
            section = sections[doc_index].label_at(start)
            inferred = bool(section)
        item = Item(
            requirement=str(it["requirement"]).strip(), category=it["category"], kind=it["kind"],
            section=section, signal=str(it.get("signal", "")).strip(), basis=str(it.get("basis", "")).strip(),
            referenced_documents=[str(r) for r in it.get("referenced_documents", []) if str(r).strip()],
            doc_index=doc_index, doc_name=doc.name, start=start, end=end, page_start=p0, page_end=p1,
            quote=quote, match=match, origin=origin, section_inferred=inferred,
            ocr=any(doc.pages[p - 1].source == "ocr" for p in range(p0, p1 + 1)),
        )
        if item.ocr:
            item.flags.append("quote comes from OCR text - check against the scanned page")
        if match.startswith("fuzzy") or match == "ellipsis":
            item.flags.append(f"model's quote differed slightly from the source ({match}); the source text is shown")
        missing = numbers_missing_from_quote(item.requirement, quote)
        if missing:
            item.flags.append("number(s) in the plain-English statement not found in the quote: "
                              + ", ".join(missing))
        if isinstance(page_hint, int) and not (p0 - 1 <= page_hint <= p1 + 1):
            item.flags.append(f"model stated page {page_hint}; quote located on page {item.pages}")
        return item


def order_items(items: list[Item]) -> list[Item]:
    """Report order (requirements by category, then limits, then unresolved), numbered R001..."""
    def key(i: Item):
        group = 2 if i.unresolved_refs else (1 if i.kind == "submission_limit" else 0)
        cat = prompts.CATEGORIES.index(i.category) if group == 0 else 0
        return (group, cat, i.doc_index, i.start)
    items = sorted(items, key=key)
    for n, it in enumerate(items, 1):
        it.id = f"R{n:03d}"
    return items


def _split_chunk_text(text: str) -> list[str] | None:
    """Split a chunk's text roughly in half on a page marker (or line) boundary."""
    marks = [i for i in range(len(text)) if text.startswith("=== PAGE ", i)]
    if len(marks) >= 2:
        mid = marks[len(marks) // 2]
        header = text[: marks[0]]
        # repeat the boundary page in both halves
        prev = marks[len(marks) // 2 - 1]
        return [text[:mid], header + text[prev:]]
    lines = text.split("\n")
    if len(lines) < 4:
        return None
    h = len(lines) // 2
    return ["\n".join(lines[: h + 3]), "\n".join(lines[h - 3:])]


def dedupe(items: list[Item]) -> tuple[list[Item], int]:
    """Merge duplicates produced by overlapping chunks. Conservative: a duplicate is
    harmless, a wrongly merged requirement is a miss."""
    items = sorted(items, key=lambda i: (i.doc_index, i.start, i.end))
    kept: list[Item] = []
    dropped = 0
    for it in items:
        dup = None
        for k in reversed(kept):
            if k.doc_index != it.doc_index:
                break
            if k.end <= it.start and it.start - k.end > 2000:
                break
            ov = min(k.end, it.end) - max(k.start, it.start)
            if ov <= 0 or ov / max(1, min(k.end - k.start, it.end - it.start)) < 0.8:
                continue
            if k.kind != it.kind or not same_numbers(k.requirement, it.requirement):
                continue
            sim = fuzz.token_set_ratio(k.requirement, it.requirement)
            if (k.origin != it.origin and sim >= 85) or sim >= 97:
                dup = k
                break
        if dup is None:
            kept.append(it)
        else:
            dropped += 1
            if it.end - it.start > dup.end - dup.start:  # keep the fuller quote
                dup.start, dup.end, dup.quote = it.start, it.end, it.quote
                dup.page_start, dup.page_end = it.page_start, it.page_end
            for f in it.flags:
                if f not in dup.flags:
                    dup.flags.append(f)
            for r in it.referenced_documents:
                if r not in dup.referenced_documents:
                    dup.referenced_documents.append(r)
    return kept, dropped


def _unverified_covered(u: Unverified, items: list[Item]) -> bool:
    for it in items:
        if it.doc_name != u.doc_name:
            continue
        if isinstance(u.stated_page, int) and not (it.page_start - 1 <= u.stated_page <= it.page_end + 1):
            continue
        if same_numbers(u.requirement, it.requirement) and fuzz.token_set_ratio(u.requirement, it.requirement) >= 90:
            return True
    return False
