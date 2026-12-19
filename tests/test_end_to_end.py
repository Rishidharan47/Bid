"""Whole pipeline on a synthetic pack (text PDF, a referenced annex, a scanned appendix) with a
fake model that copies quotes imperfectly, misses one requirement and invents one."""

from tender_extract.pipeline import Pipeline
from tender_extract.render import render_markdown

from .conftest import FakeLLM


def run(pack):
    llm = FakeLLM()
    res = Pipeline(llm, chunk_chars=1200, workers=2).run(pack)  # tiny chunks: forces overlap + merging
    return res, llm


def test_pipeline(pack):
    res, llm = run(pack)
    assert res.complete
    assert len(res.chunks) > 3
    reqs = {i.requirement: i for i in res.items}
    text = render_markdown(res)

    # every reported quote is the verbatim source text
    for it in res.items:
        src = " ".join(res.docs[it.doc_index].text[it.start:it.end].split())
        assert it.quote == src

    # imperfect model quotes were anchored to the real text
    ins = next(i for i in res.items if "Employer's Liability" in i.requirement)
    assert ins.page_start == 2 and ins.category == "insurance" and "Employer's Liability" in ins.quote
    hy = next(i for i in res.items if "data-protection" in i.requirement)
    assert "require- ments" in hy.quote and hy.page_start == 3
    late = next(i for i in res.items if "12:00 noon" in i.requirement)
    assert late.quote.endswith("will be rejected.")

    # the limit is reported separately
    assert any(i.kind == "submission_limit" and "1,500 words" in i.quote for i in res.items)

    # reference to a document in the pack resolves; a missing one is unresolved
    annex = next(i for i in res.items if "Annex C" in i.requirement)
    assert annex.unresolved_refs == []
    sched = next(i for i in res.items if "Schedule 7" in i.requirement)
    assert sched.unresolved_refs == ["Schedule 7 (Security Requirements)"]
    assert "## 3. Unresolved references" in text and "Schedule 7" in text.split("## 3.")[1].split("## 4.")[0]

    # the invented requirement is never reported, but is listed for manual checking
    assert not any("50 cleaning staff" in r for r in reqs)
    assert any("50 cleaning staff" in u.requirement for u in res.unverified)

    # the requirement the model missed in pass 1 was recovered by the recall check, quoting the source
    exp = next(i for i in res.items if i.category == "experience")
    assert exp.origin == "recall check" and "3 years' experience" in exp.quote and exp.page_start == 5

    # post-award obligation was excluded, with a reason, in the audit appendix; the desirable
    # ISO 14001 sentence has no mandatory keyword so it is neither a requirement nor a candidate
    excluded = " ".join(e.sentence for e in res.excluded)
    assert "monthly reports" in excluded
    assert not any("14001" in i.quote for i in res.items)

    # overlapping chunks did not produce duplicates
    assert len({(i.doc_index, i.start, i.end) for i in res.items}) == len(res.items)
    assert len([i for i in res.items if "DBS" in i.requirement]) == 1

    # scanned appendix was OCR'd and the CQC requirement anchored to OCR text, flagged as OCR
    scan = res.docs[2]
    assert scan.ocr_pages == [1]
    cqc = next(i for i in res.items if "CQC" in i.requirement)
    assert cqc.ocr and any("OCR" in f for f in cqc.flags)
    assert cqc.category == "registration"


def test_failed_chunk_marks_report_incomplete(pack):
    from tender_extract.llm import LLMError

    class Failing(FakeLLM):
        def call(self, system, user, schema, label):
            if "chunk 1.2" in label:
                raise LLMError("boom")
            return super().call(system, user, schema, label)

    res = Pipeline(Failing(), chunk_chars=1200, workers=2).run(pack)
    assert not res.complete
    md = render_markdown(res)
    assert "INCOMPLETE REPORT" in md and "boom" in md


def test_truncated_output_splits_chunk(pack):
    from tender_extract.llm import OutputTruncated

    class Truncating(FakeLLM):
        def call(self, system, user, schema, label):
            if "part" not in label and "chunk 1.1" in label and "triage" not in label:
                raise OutputTruncated("too long")
            return super().call(system, user, schema, label)

    res = Pipeline(Truncating(), chunk_chars=100000, workers=1).run(pack)
    assert res.complete
    assert any("DBS" in i.requirement for i in res.items)
