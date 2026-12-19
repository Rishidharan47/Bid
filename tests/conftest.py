"""Shared fixtures: a synthetic tender pack with known requirements, and a fake model."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

ITT_PAGES = [
    # page 1
    ["Invitation to Tender - Cleaning Services Contract", "", "1. Introduction",
     "The Council invites tenders for cleaning services at its civic buildings.",
     "Bidders should read all documents carefully."],
    # page 2
    ["3. Selection Criteria (Pass/Fail)", "3.1 Insurance",
     "The Bidder must hold Employer's Liability insurance of at least £5,000,000",
     "and Public Liability insurance of at least £10 million.",
     "3.2 Economic and Financial Standing",
     "Bidders shall have a minimum annual turnover of £2,000,000 in each of the last two",
     "financial years."],
    # page 3: requirement with a line-break hyphen
    ["3.3 Quality Management",
     "Bidders must hold a current ISO 9001 certification. Tenders from bidders without it",
     "will be rejected.",
     "Bidders should ideally hold ISO 14001 (desirable; this will be scored).",
     "3.4 Data Protection",
     "Bidders must demonstrate full compliance with the data-protection require-",
     "ments of the Council's information governance policy."],
    # page 4: submission rules and references
    ["4. Submission Instructions",
     "4.1 Responses to Question 5 must not exceed 1,500 words.",
     "4.2 Tenders must be submitted via the portal by 12:00 noon on 3 March 2027; late",
     "tenders will be rejected.",
     "4.3 Bidders must complete and return Annex C (Form of Tender).",
     "4.4 Bidders must comply with Schedule 7 (Security Requirements)."],
    # page 5: excluded material + a requirement the fake model 'misses' in pass 1
    ["5. Evaluation",
     "Quality questions will be scored 0-5 and weighted at 60%.",
     "The Contractor shall provide monthly reports during the Contract Period.",
     "A minimum of 3 years' experience delivering similar contracts is required."],
    # page 6
    ["6. Staffing", "All operatives must hold a valid enhanced DBS check."],
]

ANNEX_C = [["Annex C - Form of Tender", "We offer to provide the services in accordance with the ITT."]]

SCANNED_TEXT = [
    "Appendix 2 - Registration",
    "",
    "Bidders must be registered with the Care",
    "Quality Commission (CQC) at the date of",
    "tender submission.",
]


def _text_pdf(path: Path, pages: list[list[str]]) -> None:
    from fpdf import FPDF

    pdf = FPDF(format="A4")
    pdf.add_font("dv", fname=FONT)
    pdf.set_font("dv", size=11)
    for lines in pages:
        pdf.add_page()
        for line in lines:
            pdf.cell(0, 7, line, new_x="LMARGIN", new_y="NEXT")
    pdf.output(str(path))


def _scanned_pdf(path: Path, lines: list[str]) -> None:
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (1240, 1754), "white")  # A4 at 150 dpi
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT, 30)
    y = 150
    for line in lines:
        draw.text((120, y), line, fill="black", font=font)
        y += 48
    img = img.rotate(0.4, fillcolor="white")
    img.save(path, "PDF", resolution=150)


@pytest.fixture(scope="session")
def pack(tmp_path_factory) -> list[Path]:
    d = tmp_path_factory.mktemp("pack")
    itt, annex, scan = d / "ITT.pdf", d / "Annex C - Form of Tender.pdf", d / "Appendix 2 scanned.pdf"
    _text_pdf(itt, ITT_PAGES)
    _text_pdf(annex, ANNEX_C)
    _scanned_pdf(scan, SCANNED_TEXT)
    return [itt, annex, scan]


# What the fake model "finds" in pass 1: (quote as the model writes it, item fields).
# Quotes are deliberately imperfect copies to exercise anchoring.
FAKE_EXTRACTIONS = [
    ("The Bidder must hold Employer\u2019s Liability insurance of at least \u00a35,000,000",  # curly apostrophe
     dict(requirement="The bidder must hold Employer's Liability insurance of at least £5,000,000.",
          category="insurance", section="3.1")),
    ("and Public Liability insurance of at least £10 million.",
     dict(requirement="The bidder must hold Public Liability insurance of at least £10 million.",
          category="insurance", section="3.1")),
    ("Bidders shall have a minimum annual turnover of £2,000,000 in each of the last two financial years.",
     dict(requirement="The bidder must have a minimum annual turnover of £2,000,000 in each of the last two "
                      "financial years.", category="turnover", section="3.2")),
    ("Bidders must hold a current ISO 9001 certification.  Tenders from bidders without it will be rejected.",
     dict(requirement="The bidder must hold a current ISO 9001 certification.", category="certification",
          section="3.3")),
    # line-break hyphenation removed by the model
    ("Bidders must demonstrate full compliance with the data-protection requirements of the Council's "
     "information governance policy.",
     dict(requirement="The bidder must demonstrate full compliance with the Council's data-protection "
                      "requirements.", category="other", section="3.4")),
    ("Responses to Question 5 must not exceed 1,500 words.",
     dict(requirement="The response to Question 5 must not exceed 1,500 words.", category="other",
          kind="submission_limit", section="4.1", signal="limit")),
    # ellipsis in the model's quote
    ("Tenders must be submitted via the portal by 12:00 noon on 3 March 2027; ... will be rejected.",
     dict(requirement="The bid must be submitted via the portal by 12:00 noon on 3 March 2027.",
          category="other", section="4.2")),
    ("Bidders must complete and return Annex C (Form of Tender).",
     dict(requirement="The bidder must complete and return Annex C (Form of Tender).", category="other",
          section="4.3", referenced_documents=["Annex C (Form of Tender)"])),
    ("Bidders must comply with Schedule 7 (Security Requirements).",
     dict(requirement="The bidder must comply with Schedule 7 (Security Requirements).", category="other",
          section="4.4", referenced_documents=["Schedule 7 (Security Requirements)"])),
    ("All operatives must hold a valid enhanced DBS check.",
     dict(requirement="All operatives must hold a valid enhanced DBS check.", category="staffing", section="6")),
    # fabricated quote: not in the document, must never be reported as a requirement
    ("Bidders must employ at least 50 cleaning staff.",
     dict(requirement="The bidder must employ at least 50 cleaning staff.", category="staffing", section="6")),
    # the scanned page: the model quotes clean text; OCR text may differ slightly
    ("Bidders must be registered with the Care Quality Commission (CQC) at the date of tender submission.",
     dict(requirement="The bidder must be registered with the Care Quality Commission (CQC).",
          category="registration", section="Appendix 2")),
]


def _loose(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


class FakeLLM:
    """Stands in for ClaudeJSON. Pass 1 returns FAKE_EXTRACTIONS whose key words appear in the
    chunk (on the page where they appear); triage includes the 'experience' sentence only."""

    model = "fake-model"
    effort = "high"

    def __init__(self):
        from tender_extract.llm import Usage

        self.usage = Usage()
        self.calls: list[str] = []

    def call(self, system, user, schema, label):
        self.calls.append(label)
        if "candidate" in user and "<sentence>" in user:
            decisions = []
            for cid, sentence in re.findall(r'<candidate id="(C\d+)".*?<sentence>(.*?)</sentence>', user, re.S):
                inc = "experience" in sentence
                decisions.append(dict(
                    id=cid, include=inc, reason="" if inc else "not a hard bidder requirement",
                    requirement="The bidder must have a minimum of 3 years' experience delivering similar contracts."
                    if inc else "", category="experience" if inc else "other", kind="requirement",
                    section="5" if inc else "", signal="minimum / required" if inc else "",
                    basis="'required'" if inc else "", referenced_documents=[]))
            return {"decisions": decisions}
        pages = {int(n): body for n, body in re.findall(r"=== PAGE (\d+) ===\n(.*?)=== END PAGE", user, re.S)}
        items = []
        for quote, fields in FAKE_EXTRACTIONS:
            key = _loose(quote.split("...")[0])[:40]
            for n, body in pages.items():
                lb = _loose(body)
                if key in lb or (fields["section"] == "6" and "operatives" in lb and "50" in quote):
                    items.append(dict(quote=quote, page=n, kind=fields.get("kind", "requirement"),
                                      signal=fields.get("signal", "must"), basis="stated as must/shall",
                                      referenced_documents=fields.get("referenced_documents", []),
                                      **{k: v for k, v in fields.items()
                                         if k not in ("kind", "signal", "referenced_documents")}))
                    break
            else:
                # the scanned page: match on a few OCR-robust words
                if "CQC" in quote:
                    for n, body in pages.items():
                        if "care" in body.lower() and "quality" in body.lower():
                            items.append(dict(quote=quote, page=n, kind="requirement", signal="must",
                                              basis="must", referenced_documents=[], **fields))
        return {"items": items}
