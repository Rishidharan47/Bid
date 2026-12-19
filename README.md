# Tender mandatory-requirements extractor

Command-line tool that reads a UK/EU public tender pack (one or more PDFs, text or scanned) and
writes a markdown report of every **hard pass/fail requirement** a bidder must meet. Each entry has:

- the requirement in plain English
- the exact sentence from the document, verbatim
- the document name, page number and section number
- a category: certification / insurance / turnover / experience / registration / staffing / other

Page, word and formatting limits go in their own section. Requirements that depend on documents
missing from the pack are listed under **Unresolved references** and are not interpreted.

## Usage

```bash
export ANTHROPIC_API_KEY=...        # or: ant auth login
uv run extract.py pack/*.pdf -o report.md
```

This writes `report.md` and `report.json` (the same data, machine-readable). The exit code is
`0` when every chunk was processed, `2` if any part failed (the report then starts with an
**INCOMPLETE** banner), and `1` on setup errors such as missing credentials.

Useful options:

| Option | Purpose |
|---|---|
| `--dry-run` | Text extraction, OCR, chunking and keyword scan only. Makes no API calls. |
| `--dump-text DIR` | Write the extracted text of every page, to check extraction and OCR |
| `--ocr auto\|always\|never`, `--ocr-lang eng+fra` | OCR behaviour (tesseract) |
| `--model`, `--effort` | Default `claude-opus-5-5` at effort `high` |
| `--chunk-chars N` | Chunk size (default 40,000 characters ≈ 10k tokens) |
| `--workers N` | Parallel API calls (default 4) |
| `--no-recall-check` | Skip the second pass (not recommended) |
| `--cache-dir`, `--no-cache` | Model responses are cached so re-runs don't repeat API calls |
| `--no-fallbacks` | Turn off server-side refusal fallbacks |

System requirement: `tesseract` on the PATH for scanned pages (`apt-get install tesseract-ocr`,
`brew install tesseract`).

## How it works

1. **Text.** pdfplumber extracts every page. A page is OCR'd with tesseract at 300 dpi when its text
   layer is missing, garbled (`(cid:NN)` glyphs) or thin next to a large image. The OCR text is used
   only if it recovers clearly more text than the text layer. Blank pages are kept, so page numbers
   always match the physical PDF.
2. **Chunks.** Pages are packed into ~10k-token chunks. Consecutive chunks share their boundary page,
   so a requirement that crosses a chunk edge is seen whole at least once. Nothing is truncated.
   Each page carries a hint of the section heading in force at its top, because the relevant heading
   is often pages earlier.
3. **Extraction.** Each chunk goes to Claude with structured JSON output (`output_config.format`),
   which returns requirement, quote, page, section, category, kind, mandatory signal, basis and
   referenced documents. If a response hits `max_tokens`, the chunk is split and retried. A refusal
   or API error marks the run incomplete; it is never skipped silently.
4. **Quote verification.** Every quote is located in the extracted text (exact match, then
   typography- and hyphenation-insensitive, then fuzzy ≥92% near the stated page). The report
   prints the **source text at that location**, so quotes are verbatim by construction. A quote that
   can't be located is not reported as a requirement; it goes to *Needs manual verification*.
5. **Recall check.** Every sentence in the pack containing mandatory or limit language (shall, must,
   required, minimum, pass/fail, will be rejected, word/page limits, ...) that no extracted item
   covers goes back to the model, one by one, in a second pass. Each one is either added (quoting that
   sentence) or excluded with a stated reason. Exclusions are listed in an audit appendix, so nothing
   keyword-bearing disappears without a trace.
6. **Merge and references.** Duplicates from overlapping chunks are merged conservatively: never
   when the numbers differ. Referenced documents are matched against the pack's file names, titles
   and annex/appendix/schedule/volume headings. Unmatched ones go to *Unresolved references*.
7. **Flags.** Each item can carry warnings: the quote came from OCR text; the model's quote differed
   slightly from the source; numbers in the plain-English statement are missing from the quote; the
   model's stated page differed from where the quote was found.

## What counts as "hard mandatory"

**Included:**
- Pass/fail selection criteria: turnover and financial standing, insurance, certifications,
  registrations, experience, staffing.
- Exclusion grounds and mandatory declarations.
- Submission conditions: deadline, portal, required forms, no alterations.
- Minimum-score thresholds that eliminate a bid.
- Specification requirements only where the documents make them pass/fail at tender stage.

**Excluded:**
- Scored or weighted criteria.
- Anything desirable or "should".
- The authority's own obligations.
- Contract-performance obligations that apply only after award.

The excluded keyword sentences appear in the report's appendix with the reason for each. See
`tender_extract/prompts.py`.

## Limits to keep in mind

- Page numbers are physical PDF pages, not the numbers printed on the page.
- OCR text can contain recognition errors. Quotes from OCR'd pages are flagged; check them
  against the scan.
- Requirements stated only in images, charts or embedded spreadsheets are not visible to the tool
  beyond what OCR recovers.
- Section numbers come from the model, guided by heading hints. Where the model gave none, a
  heuristic label is shown and marked "(inferred)".

## Development

```bash
uv run pytest -q
```

The tests use synthetic PDFs (text, a scanned page, a present annex and a missing schedule) and a
fake model that copies quotes imperfectly, misses a requirement and invents one. They check that:

- every printed quote is the source text
- the invented requirement never appears as a requirement
- the missed requirement is recovered by the recall check
- OCR, limits, unresolved references, chunk failures and truncation are handled

`tests/test_llm_client.py` runs the real Anthropic SDK against a mocked HTTP transport to check the
request shape and the streamed-response handling.
