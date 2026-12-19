"""Extract hard mandatory eligibility requirements from UK/EU tender packs.

Usage:
    uv run extract.py pack/*.pdf -o report.md

Credentials: set ANTHROPIC_API_KEY (or sign in with `ant auth login`).
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from tender_extract.llm import DEFAULT_MODEL, ClaudeJSON, LLMError
from tender_extract.pipeline import Pipeline
from tender_extract.render import render_json, render_markdown


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdfs", nargs="+", type=Path, help="tender pack PDF files")
    ap.add_argument("-o", "--output", type=Path, default=Path("report.md"), help="markdown report path")
    ap.add_argument("--json", type=Path, default=None,
                    help="also write machine-readable results (default: <output>.json)")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--chunk-chars", type=int, default=40000,
                    help="approximate characters per chunk sent to the model (default 40000 ≈ 10k tokens)")
    ap.add_argument("--workers", type=int, default=4, help="parallel API calls")
    ap.add_argument("--ocr", default="auto", choices=["auto", "always", "never"],
                    help="OCR scanned pages (auto), every page, or none")
    ap.add_argument("--ocr-lang", default="eng", help="tesseract language(s), e.g. eng+fra")
    ap.add_argument("--no-recall-check", action="store_true",
                    help="skip the second pass that re-checks every uncaptured keyword sentence (not recommended)")
    ap.add_argument("--no-fallbacks", action="store_true",
                    help="disable server-side refusal fallbacks (needed on platforms without them)")
    ap.add_argument("--cache-dir", type=Path, default=Path(".tender_cache"),
                    help="cache of model responses, so re-runs don't repeat API calls")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--dump-text", type=Path, default=None,
                    help="write the extracted text of every page to this directory (for checking)")
    ap.add_argument("--dry-run", action="store_true",
                    help="extract text, OCR, chunk and keyword-scan only; no API calls")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S", stream=sys.stderr)
    for noisy in ("pdfminer", "httpx", "httpx2", "anthropic", "PIL"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    missing = [p for p in args.pdfs if not p.is_file()]
    if missing:
        ap.error("not found: " + ", ".join(map(str, missing)))

    llm = None
    if not args.dry_run:
        llm = ClaudeJSON(model=args.model, effort=args.effort,
                         cache_dir=None if args.no_cache else args.cache_dir,
                         use_fallbacks=not args.no_fallbacks)
        try:
            llm.preflight()
        except LLMError as exc:
            logging.error("%s", exc)
            return 1
    pipe = Pipeline(llm, chunk_chars=args.chunk_chars, workers=args.workers,
                    recall_check=not args.no_recall_check, ocr=args.ocr, ocr_lang=args.ocr_lang)
    res = pipe.run(args.pdfs, dry_run=args.dry_run)

    if args.dump_text:
        for d in res.docs:
            out = args.dump_text / d.path.stem
            out.mkdir(parents=True, exist_ok=True)
            for p in d.pages:
                (out / f"page_{p.number:04d}_{p.source}.txt").write_text(p.text)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(render_markdown(res))
    json_path = args.json or args.output.with_suffix(".json")
    json_path.write_text(render_json(res))
    logging.info("Wrote %s and %s", args.output, json_path)

    if not res.complete:
        logging.error("INCOMPLETE: %d part(s) failed; see the report's Processing failures section",
                      len(res.failures))
        return 2
    if not args.dry_run:
        logging.info("%d items, %d need manual verification", len(res.items), len(res.unverified))
    return 0


if __name__ == "__main__":
    sys.exit(main())
