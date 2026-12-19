"""Prompts and JSON schemas. Bump PROMPT_VERSION whenever any text here changes so that
cached model responses are not reused across prompt changes."""

PROMPT_VERSION = "2026-12-19.1"

CATEGORIES = ["certification", "insurance", "turnover", "experience", "registration", "staffing", "other"]
KINDS = ["requirement", "submission_limit"]

RULES = """\
WHAT COUNTS AS A HARD MANDATORY REQUIREMENT
A hard mandatory requirement is anything a bidder (or its bid) must satisfy where failure means
the bid is rejected, excluded, disqualified, deemed non-compliant, not evaluated further, or
marked "fail". Mandatory force is signalled by words such as "shall", "must", "mandatory",
"required", "minimum", "pass/fail", "will be rejected", "will be excluded", "will not be
considered/evaluated", "essential", or by a pass/fail column, a "Mandatory" label, or a lead-in
such as "The following are mandatory:".

INCLUDE (kind = "requirement"):
- Selection / eligibility criteria assessed pass/fail: minimum turnover or other economic and
  financial standing tests (accounts, ratios, credit scores, parent company guarantees); insurance
  types and minimum levels of cover; certifications and accreditations (ISO 9001/14001/27001/45001,
  Cyber Essentials, CHAS, SSIP, Constructionline, etc.); registrations and licences (Companies
  House, CQC, Ofsted, FCA, SIA, Gas Safe, waste carrier, professional bodies, VAT); minimum
  experience (years trading, number/value/type of comparable contracts, references); staffing
  (qualifications, minimum numbers, key personnel, DBS/vetting/security clearance, right to work).
- Exclusion grounds and mandatory declarations (e.g. bidders convicted of listed offences will be
  excluded; must confirm compliance with the Modern Slavery Act / provide a Carbon Reduction Plan /
  comply with data protection law), where stated as must/shall/pass-fail.
- Submission compliance conditions: deadline, required submission method or portal, documents or
  forms that must be completed, signed or returned, language/currency, prohibitions on altering
  documents, canvassing or collusion that lead to disqualification, tender validity period, price
  caps or budgets that lead to rejection if exceeded.
- Minimum-score thresholds that eliminate a bid (e.g. "any bid scoring below 2 on question 4 will be
  rejected") - the threshold is a hard requirement even though the question itself is scored.
- Technical or specification requirements ONLY where the documents make them pass/fail at tender
  stage (labelled mandatory or pass/fail, or non-compliance leads to rejection).

INCLUDE (kind = "submission_limit") - always, whether or not a consequence is stated:
- Page limits, word or character limits, limits on the number of case studies/attachments,
  font, font size, line spacing, margins, page size, file type, file size, naming rules, and any
  other formatting or length constraint on the response.

EXCLUDE:
- Scored or weighted criteria and quality questions (unless a minimum-score threshold applies, see
  above), and anything described as desirable, preferred, encouraged, ideal, or introduced with
  "should" / "may" / "could" unless the text makes it pass/fail.
- Obligations of the contracting authority ("the Authority will ...").
- Contract-performance obligations that apply only after award ("the Supplier shall provide monthly
  reports during the Contract Period") unless the documents say bidders must meet, commit to or
  evidence them at tender stage on a pass/fail basis.
- Definitions, background, process descriptions and information-only questions with no bidder
  obligation.

CATEGORIES (pick exactly one):
- certification: accreditations and certified standards (ISO, Cyber Essentials, CHAS, SSIP, ...)
- insurance: any insurance type or level of cover
- turnover: turnover and all economic/financial standing tests
- experience: previous contracts, case studies, references, years of experience or trading
- registration: legal/regulatory registration, licences, professional body membership
- staffing: personnel numbers, qualifications, key staff, vetting/DBS/clearance
- other: everything else (exclusion grounds, declarations, submission rules, deadlines, forms,
  limits, policies, minimum-score thresholds, price caps, ...)

FIELDS
- requirement: one plain-English sentence ("The bidder must ..." / "The bid must ..."). Preserve every
  number, amount, currency, unit, date and qualifier exactly as written. Add nothing that is not in
  the text.
- quote: copied CHARACTER-FOR-CHARACTER from the page text: same spelling, capitalisation,
  punctuation, numbering and symbols; do not fix typos or OCR errors. One contiguous passage from
  one place - never join separate passages, never use "..." or brackets to skip words. Quote the
  whole sentence, bullet or table row that states the requirement (if longer than about 80 words,
  the shortest contiguous stretch that contains the whole requirement).
- page: the number in the "=== PAGE n ===" marker where the quote starts.
- section: the section / paragraph / question number the quote sits under, as printed (e.g. "3.2.1",
  "Part 2", "Annex B para 4", "Q1.1(p)", "Table 3"). Use the nearest label printed before the quote;
  the "[section context ...]" lines tell you what was in force at the top of each page. Empty string
  if there is none.
- signal: the word(s) that make it mandatory ("must", "shall", "minimum", "Pass/Fail", "will be
  rejected", ...), or "limit" for a submission_limit.
- basis: a short reason this is hard pass/fail rather than scored or desirable, e.g. "'must' + 'will be
  rejected' in 4.2", "Pass/Fail column of SQ table", "minimum threshold stated in Part 3".
- referenced_documents: names of OTHER documents of the tender pack that the requirement relies on
  (annexes, appendices, schedules, volumes, forms, templates, specifications, questionnaires,
  contract terms, guidance), named as in the text, e.g. "Appendix B - Pricing Schedule". Do NOT
  list legislation, public standards or certifications, procurement policy notes, websites, or
  sections of the same document. Empty list if none.
"""

EXTRACT_SYSTEM = f"""\
You are a meticulous UK/EU public-procurement compliance analyst. You are given an excerpt of a
tender document (ITT, selection questionnaire, specification, instructions, annex, form ...) with
page markers, and you must list EVERY hard mandatory requirement in it.

A missed hard requirement is the worst possible error: read every line of every page, including
tables, footnotes, boxed notes, form instructions and headers of pass/fail tables. The excerpt may
start or end mid-document and its first/last page may also appear in a neighbouring excerpt;
extract everything on every page shown. Make one item per distinct requirement: if one sentence or
table lists several distinct requirements (e.g. three insurance types with different levels), make
one item per requirement, each quoting the specific sentence, bullet or row. If the same
requirement is restated in several places, include each place as its own item.

{RULES}
Return only items supported by the text in this excerpt. If there are none, return an empty list.
"""

TRIAGE_SYSTEM = f"""\
You are a meticulous UK/EU public-procurement compliance analyst performing a recall check. A
keyword scanner flagged sentences from a tender pack that contain mandatory-sounding or limit
language and that were NOT captured by an earlier extraction pass. For each candidate decide
whether the candidate sentence itself states a hard mandatory requirement or a submission limit
under the rules below, using the surrounding context to judge (e.g. a "Pass/Fail" lead-in or a
"desirable" heading). Decide every candidate; do not skip any.

{RULES}
For each candidate return: id (as given), include (true/false), reason (short; for exclusions say
why, e.g. "scored criterion", "authority obligation", "post-award contract obligation",
"definition", "not a requirement"). When include is true also fill requirement, category, kind,
section, signal, basis and referenced_documents as defined above (the quote is the candidate
sentence itself). When include is false use empty strings, "other", "requirement" and an empty
list for those fields.
"""

_ITEM_PROPS = {
    "requirement": {"type": "string"},
    "category": {"type": "string", "enum": CATEGORIES},
    "kind": {"type": "string", "enum": KINDS},
    "section": {"type": "string"},
    "signal": {"type": "string"},
    "basis": {"type": "string"},
    "referenced_documents": {"type": "array", "items": {"type": "string"}},
}

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    **_ITEM_PROPS,
                    "quote": {"type": "string"},
                    "page": {"type": "integer"},
                },
                "required": ["requirement", "quote", "page", "section", "category", "kind",
                             "signal", "basis", "referenced_documents"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}

TRIAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "include": {"type": "boolean"},
                    "reason": {"type": "string"},
                    **_ITEM_PROPS,
                },
                "required": ["id", "include", "reason", "requirement", "category", "kind", "section",
                             "signal", "basis", "referenced_documents"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["decisions"],
    "additionalProperties": False,
}


def extract_user_message(chunk_text: str, chunk_id: str, page_range: str) -> str:
    return (
        f"Excerpt {chunk_id} (pages {page_range}). List every hard mandatory requirement and every "
        f"submission limit in it.\n\n{chunk_text}"
    )


def triage_user_message(candidates_block: str) -> str:
    return (
        "Decide each candidate below. Return one decision per candidate id.\n\n" + candidates_block
    )
