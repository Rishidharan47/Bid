from pathlib import Path

from tender_extract.anchor import DocIndex, normalize
from tender_extract.checks import numbers_missing_from_quote, same_numbers
from tender_extract.pdftext import Document, Page
from tender_extract.pipeline import Item, dedupe
from tender_extract.recall import segment_document
from tender_extract.refs import PackIndex


def doc(*pages: str, name="t.pdf") -> Document:
    return Document(path=Path(name), name=name, sha256="x",
                    pages=[Page(i + 1, t, "text") for i, t in enumerate(pages)])


# ---------------------------------------------------------------- anchoring
def test_exact_and_typography():
    d = doc("Intro.", "The Bidder\u2019s insurance must be \u201cin force\u201d \u2013 at all times.")
    a = DocIndex(d).find("The Bidder's insurance must be \"in force\" - at all times.", 2)
    assert a and a.method == "exact"
    assert d.text[a.start:a.end] == "The Bidder\u2019s insurance must be \u201cin force\u201d \u2013 at all times."


def test_line_break_hyphenation_and_lost_spaces():
    d = doc("Bidders must meet the require-\nments set out here.\nMinimumturnover of £1m.")
    idx = DocIndex(d)
    a = idx.find("Bidders must meet the requirements set out here.", 1)
    assert a and a.method == "loose"
    assert idx.span_text(a.start, a.end) == "Bidders must meet the require- ments set out here."
    assert idx.find("Minimum turnover of £1m.", 1).method == "loose"


def test_fabricated_quote_is_rejected():
    d = doc("Bidders must hold ISO 9001.", "Nothing about staff numbers here.")
    assert DocIndex(d).find("Bidders must employ at least 50 staff on the contract at all times.", 2) is None


def test_small_slip_fuzzy_returns_source_text():
    src = "Tenderers must provide evidence of public liability insurance of not less than ten million pounds."
    d = doc(src)
    idx = DocIndex(d)
    a = idx.find("Tenderers must provide evidence of public liabilty insurance of not less than ten million pounds.", 1)
    assert a and a.method == "fuzzy"
    assert idx.span_text(a.start, a.end) == src  # printed quote is the source, not the model's copy


def test_ellipsis_spans_contiguous_source():
    src = "Tenders must arrive by noon on 3 March; any tender that arrives after that time will be rejected."
    idx = DocIndex(doc(src))
    a = idx.find("Tenders must arrive by noon on 3 March; ... will be rejected.", 1)
    assert a and a.method == "ellipsis" and idx.span_text(a.start, a.end) == src


def test_repeated_quote_prefers_stated_page():
    d = doc("Bidders must hold ISO 9001.", "x", "y", "Bidders must hold ISO 9001.")
    idx = DocIndex(d)
    assert idx.pages_of(*_span(idx.find("Bidders must hold ISO 9001.", 4))) == (4, 4)
    assert idx.pages_of(*_span(idx.find("Bidders must hold ISO 9001.", 1))) == (1, 1)


def _span(a):
    return a.start, a.end


def test_quote_across_page_break():
    d = doc("The bidder must hold employer's liability", "insurance of £5m.")
    idx = DocIndex(d)
    a = idx.find("The bidder must hold employer's liability insurance of £5m.", 1)
    assert a and idx.pages_of(a.start, a.end) == (1, 2)


def test_normalize_ligatures():
    assert normalize("\ufb01nancial") == "financial"


# ---------------------------------------------------------------- recall segmentation
def test_segments_find_triggers_and_split_bullets():
    d = doc("Introduction text here.\nThe following are mandatory:\n\u2022 ISO 9001 must be held\n"
            "\u2022 Turnover of at least \u00a32m\nResponses are limited to 500 words. Nice day.")
    segs = [s for s in segment_document(d, 0) if s.triggers]
    texts = [s.text for s in segs]
    assert any("ISO 9001 must be held" in t and "Turnover" not in t for t in texts)
    assert any(t.startswith("\u2022 Turnover of at least") for t in texts)
    assert any("500 words" in t for t in texts)
    assert not any("Nice day" in t for t in texts)


# ---------------------------------------------------------------- references
def test_reference_resolution(tmp_path):
    a = doc("Invitation to Tender\nSee Annex D for details.", "Annex B - Pricing Schedule\nPrices here.",
            name="ITT.pdf")
    b = Document(path=Path("Appendix 3 - Specification.pdf"), name="Appendix 3 - Specification.pdf",
                 sha256="y", pages=[Page(1, "Specification of services", "text")])
    pack = PackIndex.build([a, b])
    assert pack.resolves("Annex B - Pricing Schedule")
    assert pack.resolves("Appendix 3")
    assert not pack.resolves("Annex D")  # only mentioned in prose, not present
    assert not pack.resolves("Schedule 7 (Security Requirements)")
    assert pack.resolves("the Pricing Schedule")
    assert not pack.resolves("Framework Agreement")


# ---------------------------------------------------------------- numbers / dedupe
def test_numbers_check():
    assert numbers_missing_from_quote("at least £5m", "not less than £5,000,000") == []
    assert numbers_missing_from_quote("at least £10m", "not less than £5,000,000") == ["10 m"]
    assert numbers_missing_from_quote("3 years", "three years' experience") == []
    assert not same_numbers("Employer's liability £5m", "Public liability £10m")


def _item(req, s, e, origin, kind="requirement"):
    return Item(req, "insurance", kind, "", "", "", [], 0, "t.pdf", s, e, 1, 1, "q", "exact", origin)


def test_dedupe_merges_overlap_duplicates_but_not_distinct_requirements():
    items = [
        _item("Bidder must hold employer's liability insurance of £5m", 0, 100, "chunk 1"),
        _item("The bidder must hold employer's liability insurance of at least £5m", 0, 100, "chunk 2"),
        _item("Bidder must hold public liability insurance of £10m", 0, 100, "chunk 1"),
    ]
    kept, dropped = dedupe(items)
    assert dropped == 1 and len(kept) == 2
