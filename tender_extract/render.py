"""Render a Result to markdown (and JSON)."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone

from .pipeline import Item, Result
from .prompts import CATEGORIES

_MD_SPECIAL = re.compile(r"([\\`*_\[\]<>|#])")


def esc(text: str) -> str:
    """Escape markdown syntax so text renders exactly as written."""
    text = _MD_SPECIAL.sub(r"\\\1", text)
    return re.sub(r"^(\s*)(\d+)\.(\s)", r"\1\2\\.\3", text)  # "3. Foo" would become a list


def _cell(text: str, limit: int | None = None) -> str:
    t = " ".join(text.split())
    if limit and len(t) > limit:
        t = t[: limit - 1].rsplit(" ", 1)[0] + "…"
    return esc(t)


def _section(it: Item) -> str:
    if not it.section:
        return "—"
    return esc(it.section) + (" (inferred)" if it.section_inferred else "")


def _entry(it: Item, show_refs: bool = True) -> list[str]:
    out = [f"#### {it.id} · {it.category}" + (" · submission limit" if it.kind == "submission_limit" else ""),
           "",
           f"**Requirement:** {esc(it.requirement)}",
           "",
           f"> {esc(it.quote)}",
           "",
           f"**Source:** {esc(it.doc_name)}, page {it.pages}, section {_section(it)}  ",
           f"**Mandatory signal:** {esc(it.signal) or '—'} — {esc(it.basis) or '—'}"]
    if show_refs and it.referenced_documents:
        out.append(f"  \n**Refers to:** {esc('; '.join(it.referenced_documents))}")
    if it.unresolved_refs:
        out.append(f"  \n**Not in the pack:** {esc('; '.join(it.unresolved_refs))}")
    for f in it.flags:
        out.append(f"  \n⚠️ {esc(f)}")
    if it.origin == "recall check":
        out.append("  \n_Found by the keyword recall check (second pass)._")
    out.append("")
    return out


def render_markdown(res: Result) -> str:
    L: list[str] = []
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    L += ["# Mandatory eligibility requirements report", ""]
    if res.dry_run:
        L += ["> **DRY RUN — no requirements were extracted.** Only text extraction, OCR, chunking and the "
              "keyword scan were run.", ""]
    elif not res.complete:
        L += ["> ⛔ **INCOMPLETE REPORT.** Some parts of the pack could not be processed (see *Processing "
              "failures* below). Requirements on those pages may be missing. Do not rely on this report "
              "until it has been re-run successfully.", ""]

    L += [f"Generated {now}" + (f" with `{res.model}` (effort `{res.effort}`)" if res.model else "") + ".", "",
          "Page numbers are physical PDF page numbers (page 1 = first page of the file), which can differ "
          "from numbers printed on the pages. Quotes are copied from the extracted text of the document "
          "(line breaks shown as spaces); every quote was located in the source text before inclusion.", ""]

    L += ["## Documents", "", "| # | Document | Pages | OCR'd pages | SHA-256 (first 12) |", "|---|---|---|---|---|"]
    for i, d in enumerate(res.docs, 1):
        ocr = ", ".join(map(str, d.ocr_pages)) or "none"
        L.append(f"| {i} | {esc(d.name)} | {len(d.pages)} | {_cell(ocr, 80)} | `{d.sha256[:12]}` |")
    L.append("")

    if res.dry_run:
        L += _processing(res)
        return "\n".join(L)

    reqs = [i for i in res.items if i.kind == "requirement" and not i.unresolved_refs]
    limits = [i for i in res.items if i.kind == "submission_limit" and not i.unresolved_refs]
    unresolved = [i for i in res.items if i.unresolved_refs]

    counts = Counter(i.category for i in reqs)
    L += ["## Summary", "",
          f"- **{len(reqs)}** mandatory requirement(s)",
          f"- **{len(limits)}** page / word / formatting limit(s)",
          f"- **{len(unresolved)}** requirement(s) that depend on documents not in the pack (unresolved references)",
          f"- **{len(res.unverified)}** item(s) needing manual verification", "",
          "| Category | Count |", "|---|---|"]
    for c in CATEGORIES:
        L.append(f"| {c} | {counts.get(c, 0)} |")
    L.append("")

    L += ["## Index", "", "| ID | Category | Requirement | Document | Page | Section |", "|---|---|---|---|---|---|"]
    for it in res.items:
        cat = "limit" if it.kind == "submission_limit" else it.category
        if it.unresolved_refs:
            cat += " (unresolved)"
        L.append(f"| {it.id} | {cat} | {_cell(it.requirement, 140)} | {esc(it.doc_name)} | {it.pages} | {_section(it)} |")
    L.append("")

    L += ["## 1. Mandatory requirements", ""]
    if not reqs:
        L += ["_None found._", ""]
    for cat in CATEGORIES:
        group = [i for i in reqs if i.category == cat]
        if not group:
            continue
        L += [f"### {cat.capitalize()} ({len(group)})", ""]
        for it in group:
            L += _entry(it)

    L += ["## 2. Page, word and formatting limits", "",
          "Limits on the length or format of the response. Breaching these can disqualify a bid even where "
          "the document does not say so explicitly.", ""]
    if not limits:
        L += ["_None found._", ""]
    for it in limits:
        L += _entry(it)

    L += ["## 3. Unresolved references", "",
          "These requirements depend on documents that are not in the supplied pack, so their full content "
          "cannot be determined. Obtain the referenced documents and check them.", ""]
    if not unresolved:
        L += ["_None._", ""]
    else:
        missing = Counter(r for i in unresolved for r in i.unresolved_refs)
        L += ["Missing documents referred to:", ""]
        for r, n in missing.most_common():
            L.append(f"- {esc(r)} ({n} requirement{'s' if n > 1 else ''})")
        L.append("")
        for it in unresolved:
            L += _entry(it, show_refs=False)

    L += ["## 4. Needs manual verification", "",
          "The model reported these, but the quote could not be confirmed in the source text, or a recall "
          "check could not be completed. They are **not** counted as requirements above, and no quote is "
          "shown because none could be verified. Check each location by hand.", ""]
    if not res.unverified:
        L += ["_None._", ""]
    else:
        L += ["| Reported requirement / sentence | Document | Stated page | Section | Why |", "|---|---|---|---|---|"]
        for u in res.unverified:
            L.append(f"| {_cell(u.requirement, 220)} | {esc(u.doc_name)} | {u.stated_page or '—'} | "
                     f"{_cell(u.section) or '—'} | {_cell(u.reason)} |")
        L.append("")

    L += _processing(res)
    return "\n".join(L)


def _processing(res: Result) -> list[str]:
    L = ["## Processing log", ""]
    total_pages = sum(len(d.pages) for d in res.docs)
    L += [f"- Pages read: {total_pages} across {len(res.docs)} document(s); "
          f"{sum(len(d.ocr_pages) for d in res.docs)} OCR'd; "
          f"{sum(1 for d in res.docs for p in d.pages if p.source == 'blank')} blank.",
          f"- Chunks: {len(res.chunks)} (consecutive chunks share their boundary page)."]
    for d in res.docs:
        low = [f"{p.number} ({p.ocr_confidence:.0f}%)" for p in d.pages
               if p.source == "ocr" and p.ocr_confidence is not None and p.ocr_confidence < 80]
        if low:
            L.append(f"- ⚠️ Low OCR confidence in {esc(d.name)}: pages {', '.join(low)}. Check these pages by hand.")
        notes = [f"{p.number}: {p.note}" for p in d.pages if p.note]
        if notes:
            L.append(f"- ⚠️ {esc(d.name)} page notes: {esc('; '.join(notes))}")
    if not res.dry_run:
        L.append(f"- Duplicates merged (from overlapping chunks): {res.dropped_duplicates}.")
        if res.recall_enabled:
            L.append(f"- Recall check: {res.trigger_total} sentences contain mandatory or limit keywords; "
                     f"{res.trigger_total - res.trigger_uncovered} were covered by the extraction; "
                     f"{res.trigger_uncovered} were re-checked one by one, adding {res.recall_included} "
                     f"requirement(s) and excluding {len(res.excluded)} with reasons (appendix below).")
        else:
            L.append("- ⚠️ Recall check was DISABLED (--no-recall-check).")
        if res.usage:
            u = res.usage
            L.append(f"- API: {u['api_calls']} call(s) ({u['cached_calls']} served from cache), "
                     f"{u['input_tokens']:,} input / {u['output_tokens']:,} output tokens.")
    else:
        L.append(f"- Keyword scan: {res.trigger_total} sentences contain mandatory or limit keywords.")
    L.append("")
    if res.failures:
        L += ["### Processing failures", ""]
        L += [f"- ⛔ {esc(f)}" for f in res.failures]
        L.append("")
    if res.excluded:
        L += ["## Appendix: keyword sentences judged not to be hard requirements", "",
              "Every sentence containing mandatory-sounding language that is not quoted above, with the reason "
              "it was excluded, so the exclusions can be audited.", "",
              "<details><summary>Show " + str(len(res.excluded)) + " excluded sentences</summary>", "",
              "| Document | Page | Sentence | Reason excluded |", "|---|---|---|---|"]
        for e in sorted(res.excluded, key=lambda e: (e.doc_name, e.page)):
            L.append(f"| {esc(e.doc_name)} | {e.page} | {_cell(e.sentence, 300)} | {_cell(e.reason)} |")
        L += ["", "</details>", ""]
    return L


def render_json(res: Result) -> str:
    def item(i: Item) -> dict:
        d = asdict(i)
        d["pages"] = i.pages
        return d
    out = {
        "complete": res.complete,
        "dry_run": res.dry_run,
        "model": res.model,
        "effort": res.effort,
        "documents": [{"name": d.name, "pages": len(d.pages), "ocr_pages": d.ocr_pages, "sha256": d.sha256}
                      for d in res.docs],
        "items": [item(i) for i in res.items],
        "unverified": [asdict(u) for u in res.unverified],
        "excluded_keyword_sentences": [asdict(e) for e in res.excluded],
        "failures": res.failures,
        "stats": {"chunks": len(res.chunks), "keyword_sentences": res.trigger_total,
                  "keyword_sentences_rechecked": res.trigger_uncovered, "added_by_recall_check": res.recall_included,
                  "duplicates_merged": res.dropped_duplicates, "usage": res.usage},
    }
    return json.dumps(out, indent=2, ensure_ascii=False)
