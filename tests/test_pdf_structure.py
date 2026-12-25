"""PDF text with headings and table rows, quotes found across line breaks, and
the option that keeps only claims with a number.

All three come from the PDF table test of 2026-12-18: every gold estimate was
extracted from PDF text, but claims were lost at verification because the text
a claim quoted could not be found in the paper's text.
"""
import json

import pytest

from living_evidence.tools.extract.chunks import (
    LOOSE_QUOTE_MIN_CHARS, plan_chunks, anchor_draft, source_quote_matches, text_blocks,
)
from living_evidence.tools.extract.extractor import FakeExtractor
from living_evidence.tools.ingest import pdf_structure
from living_evidence.tools.ingest.pdf_structure import (
    markdown_to_pipeline_text, page_is_faithful, pdf_structured_text,
)
from living_evidence.tools.pipeline import extract_run
from living_evidence.tools.pipeline.extract_plan import plan_extract
from living_evidence.tools.pipeline.extract_run import (
    claims_signature, draft_has_number, run_extract,
)
from living_evidence.tools.schema.mdio import read_md, write_md
from living_evidence.tools.schema.models import Study, VenueType


# ---- Markdown from the converter -> the pipeline's text form

MARKDOWN = (
    "## **Results** \n\n"
    "Some **bold** and _italic_ text<sup>1</sup>.\n\n"
    "**Table 2** Risks of outcomes in users<br>and non-users\n\n"
    "||**Pre PSM**|**After PSM**|\n"
    "|---|---|---|\n"
    "|All-cause death, n (%)|0.578 (0.568, 0.588)|0.554 (0.542, 0.566)|\n"
    "||(continued)||\n\n"
    "PSM indicates Propensity Score Matching.\n"
)


def test_headings_paragraphs_and_table_rows_take_the_pipelines_form():
    text = markdown_to_pipeline_text(MARKDOWN)
    assert text.split("\n\n") == [
        "## Results",
        "Some bold and italic text1.",
        "Table 2\nRisks of outcomes in users and non-users\n"
        " | Pre PSM | After PSM\n"
        "All-cause death, n (%) | 0.578 (0.568, 0.588) | 0.554 (0.542, 0.566)\n"
        " | (continued) | ",
        "PSM indicates Propensity Score Matching.",
    ]
    assert [b.kind for b in text_blocks(text)] == ["heading", "paragraph", "table", "paragraph"]


def test_a_table_without_a_caption_is_still_a_table_block_and_empty_cells_are_kept():
    text = markdown_to_pipeline_text("Intro.\n\n|||**Unweighted**|\n|---|---|---|\n|Age|59.5|56.7|\n")
    assert text == "Intro.\n\nTable\n |  | Unweighted\nAge | 59.5 | 56.7"
    assert text_blocks(text)[1].kind == "table"


def test_quote_marks_of_a_running_header_and_empty_headings_are_dropped():
    assert markdown_to_pipeline_text("> 2 of 12 <u>|</u>\n\n## ** **\n\nText.") == "2 of 12 |\n\nText."


# ---- a converted page must keep what the PDF's own text prints

def test_a_page_that_lost_a_decimal_number_is_not_faithful():
    plain = "Hemiplegia or paraplegia 4 (0.9) 55 (1.1) 0.0266 0.8 0.5 0.0364"
    assert page_is_faithful(plain, "Hemiplegia or paraplegia | 4 (0.9) | 55 (1.1) | 0.0266 | 0.8 | 0.5 | 0.0364")
    assert not page_is_faithful(plain, "Hemiplegia or paraplegia 4 (09) 55 (11) 00266 08 05 00364")


def test_dois_links_and_download_stamps_are_not_counted_as_numbers():
    plain = ("Results were similar (HR 0.85).\n13652362, 2026, 1, Downloaded from "
             "https://onlinelibrary.wiley.com/doi/10.1111/eci.70140 by A University\n"
             "https://doi.org/10.1186/s12933-025-02986-0 [BB:108.1;300.47;226.32]")
    assert page_is_faithful(plain, "Results were similar (HR 0.85).")


def test_a_page_that_lost_most_of_its_words_is_not_faithful():
    plain = "Patients receiving semaglutide showed reduced hepatic decompensation during follow-up."
    assert not page_is_faithful(plain, "Hti dti epac ecompensaon")
    assert page_is_faithful("12 34", "")


def _pdf(pages):
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    for text in pages:
        doc.new_page(width=595, height=842).insert_textbox(fitz.Rect(60, 60, 535, 780), text, fontsize=10)
    return doc.tobytes()


def test_a_page_the_converter_got_wrong_is_kept_as_plain_text(monkeypatch):
    pymupdf4llm = pytest.importorskip("pymupdf4llm")
    pytest.importorskip("pymupdf4llm.helpers.document_layout")
    raw = _pdf(["Outcome and hazard ratio. Cancer 0.85 (0.75-0.96).",
                "Baseline values were 0.0266 and 0.0364 in the two groups."])
    monkeypatch.setattr(pymupdf4llm, "to_markdown", lambda doc, **kw: [
        {"text": "**Table 1** Hazard ratios\n\n|Outcome|HR|\n|---|---|\n|Cancer|0.85 (0.75-0.96)|\n"},
        {"text": "Baseline values were 00266 and 00364 in the two groups."}])
    text, details = pdf_structured_text(raw)
    first, second = text.split("\n\n", 1)
    assert first == "Table 1\nHazard ratios\nOutcome | HR\nCancer | 0.85 (0.75-0.96)"
    assert "0.0266 and 0.0364" in second and "00266" not in second
    assert details["pages"] == 2 and details["pages_kept_as_plain_text"] == [2]
    assert details["version"] == pdf_structure.STRUCTURE_VERSION


def test_no_structured_text_when_the_converter_fails_or_pages_do_not_line_up(monkeypatch):
    pymupdf4llm = pytest.importorskip("pymupdf4llm")
    pytest.importorskip("pymupdf4llm.helpers.document_layout")
    raw = _pdf(["Page one 0.5.", "Page two 0.6."])

    def boom(doc, **kw):
        raise RuntimeError("converter broke")
    monkeypatch.setattr(pymupdf4llm, "to_markdown", boom)
    assert pdf_structured_text(raw) is None
    monkeypatch.setattr(pymupdf4llm, "to_markdown", lambda doc, **kw: [{"text": "one page only"}])
    assert pdf_structured_text(raw) is None
    assert pdf_structured_text(b"not a pdf") is None


def test_the_real_converter_keeps_every_decimal_number():
    pytest.importorskip("pymupdf4llm")
    pytest.importorskip("pymupdf4llm.helpers.document_layout")
    made = pdf_structured_text(_pdf(["A study of drug X. The hazard ratio was 0.85 (95% CI 0.75-0.96).",
                                     "In women the hazard ratio was 0.79 (95% CI 0.66-0.95)."]))
    assert made is not None
    text, details = made
    for number in ("0.85", "0.75", "0.96", "0.79", "0.66", "0.95"):
        assert number in text
    assert details["pages"] == 2


# ---- the extract step reads a PDF through it, and identity stays on the plain text

def test_a_pdf_is_read_as_structured_text_once_and_kept_beside_the_store(tmp_path, monkeypatch):
    path = tmp_path / "fulltext" / "versions" / "s_1" / "extract-1.pdf"
    path.parent.mkdir(parents=True)
    path.write_bytes(_pdf(["Title of the paper. DOI: 10.1234/abc.5678. HR 0.85."]))
    calls = []

    def fake(raw):
        calls.append(len(raw))
        return "## Results\n\nTable 1\nOutcome | HR\nCancer | 0.85\n", {"pages": 1, "pages_kept_as_plain_text": []}
    monkeypatch.setattr(extract_run, "pdf_structured_text", fake)
    assert extract_run._read_fulltext(path).startswith("## Results\n\nTable 1")
    assert extract_run._read_fulltext(path).startswith("## Results")
    assert len(calls) == 1                                   # the second read used the stored text
    kept = list((tmp_path / "fulltext" / "structured").glob("*.txt"))
    assert len(kept) == 1 and kept[0].name.endswith(f".{pdf_structure.STRUCTURE_VERSION}.txt")
    assert json.loads(kept[0].with_suffix(".json").read_text())["pages"] == 1
    # the identity header is read from the PDF's own page text, not from the rebuilt text
    assert extract_run._metadata_for(path, "## Results")["dois"] == ["10.1234/abc.5678"]


def test_without_a_converter_a_pdf_is_read_as_plain_text(tmp_path, monkeypatch):
    path = tmp_path / "fulltext" / "s_1.pdf"
    path.parent.mkdir(parents=True)
    path.write_bytes(_pdf(["Plain page text with HR 0.85."]))
    monkeypatch.setattr(extract_run, "pdf_structured_text", lambda raw: None)
    assert "Plain page text with HR 0.85." in extract_run._read_fulltext(path)
    assert not (tmp_path / "fulltext" / "structured").exists()


# ---- quotes are found across the marks a line break leaves

def test_a_soft_hyphen_at_a_line_end_joins_the_word():
    source = ("For second\u00ad\nary outcomes, risks were higher for\u00a0 acute pancreati\u00ad\n"
              "tis\u00a0(HR 1.054, 95% CI 1.014\u20131.096), with no difference.")
    quote = "For secondary outcomes, risks were higher for  acute pancreatitis (HR 1.054, 95% CI 1.014–1.096)"
    (start, end), = source_quote_matches(source, quote)
    assert source[start:end].startswith("For second\u00ad\nary") and source[start:end].endswith("1.096)")


@pytest.mark.parametrize("source, quote", [
    ("maintained a reduced risk of allcause death (HR 0.646, 95% CI 0.627–0.666) and more",
     "reduced risk of all-cause death (HR 0.646, 95% CI 0.627–0.666)"),          # a hyphen lost at a line end
    ("the risk of acute pancre-\natitis was lower (HR 0.85, 95% CI 0.75-0.96) in users",
     "risk of acute pancreatitis was lower (HR 0.85, 95% CI 0.75-0.96)"),        # a word hyphenated at a line end
    ("GLP- 1 receptor agonists lowered the risk (HR 0.85, 95% CI 0.75-0.96)",
     "GLP-1 receptor agonists lowered the risk (HR 0.85, 95% CI 0.75-0.96)"),    # a space left after a hyphen
])
def test_a_quote_is_found_when_only_line_break_marks_differ(source, quote):
    (start, end), = source_quote_matches(source, quote)
    assert "0.75" in source[start:end] or "0.627" in source[start:end]


@pytest.mark.parametrize("source, quote", [
    ("risk of acute pancre-\natitis was lower (HR 0.85, 95% CI 0.75-0.96)",
     "risk of acute pancreatitis was lower (HR 0.86, 95% CI 0.75-0.96)"),        # another number
    ("a mean difference of -0.5 kg (95% CI -0.9 to -0.1) was seen",
     "a mean difference of 0.5 kg (95% CI 0.9 to 0.1) was seen"),                # a sign is not a hyphen
    ("All-cause death | 13,410 (0.9) | 250,102 (1.3) | 0.578 | 25,127 (1.6) | 0.554 (0.542, 0.566)",
     "All-cause death | 13,410 (0.9) | 25,127 (1.6) | 0.554 (0.542, 0.566)"),    # a row with cells left out
    ("all-\ncause death", "allcause death"),                                      # too short to match loosely
])
def test_a_quote_that_differs_in_content_is_still_not_found(source, quote):
    assert source_quote_matches(source, quote) == []
    assert LOOSE_QUOTE_MIN_CHARS >= 20


def test_a_loosely_found_quote_is_stored_as_the_papers_own_text():
    text = ("## Results\n\nUsers maintained a reduced risk of allcause death "
            "(HR 0.646, 95% CI 0.627–0.666) in the late phase.")
    chunk = plan_chunks(text).chunks[0]
    draft = {"finding": {"effect": "HR", "value": 0.646, "ci": [0.627, 0.666],
                         "quote": "a reduced risk of all-cause death (HR 0.646, 95% CI 0.627–0.666)"}}
    anchored = anchor_draft(draft, chunk)
    span, = anchored["_source_evidence"]
    assert span["valid"] and span["quote"] == "a reduced risk of allcause death (HR 0.646, 95% CI 0.627–0.666)"
    assert text[span["start_char"]:span["end_char"]] == span["quote"]
    assert anchored["finding"]["quote"] == span["quote"]
    assert "source quote normalized to verbatim text: finding" in anchored["_review"]


# ---- only claims with a number

NUMBER = {
    "claim_relevance": {"disposition": "protocol_specific", "reason": "matches protocol"},
    "population": {"label": "adults", "quote": "adults", "confidence": 0.9},
    "intervention": {"label": "semaglutide", "quote": "sema", "confidence": 0.9},
    "outcome": {"label": "CRC incidence", "quote": "CRC", "confidence": 0.9},
    "finding": {"effect": "HR", "value": 0.82, "ci": [0.71, 0.95], "quote": "HR 0.82"},
    "_review": [],
}
WORDS = {**NUMBER, "outcome": {"label": "Bladder cancer", "quote": "bladder", "confidence": 0.9},
         "finding": {"effect": None, "value": None, "ci": None, "direction": "no difference",
                     "quote": "comparable between the two groups"}}


def _store(tmp_path):
    (tmp_path / "studies").mkdir()
    (tmp_path / "fulltext").mkdir()
    study = Study(study_id="s_aaa1111111", venue_type=VenueType.peer_reviewed_journal,
                  identifiers={"pmid": "40000001"}, title="GLP-1 and CRC", study_type="primary")
    write_md(study, tmp_path / "studies" / "s_aaa1111111.json", body="the abstract")
    (tmp_path / "fulltext" / "s_aaa1111111.txt").write_text(
        "Full text: adults on sema, HR 0.82 for CRC; bladder comparable between the two groups.")


def test_which_drafts_carry_a_number():
    assert draft_has_number(NUMBER) and not draft_has_number(WORDS)
    assert draft_has_number({"finding": {"value": 310}})              # a count is a number
    assert not draft_has_number({"finding": {"value": True}})
    assert not draft_has_number({"finding": None}) and not draft_has_number("x")


def test_by_default_claims_in_words_are_kept(tmp_path):
    _store(tmp_path)
    result = run_extract(tmp_path, FakeExtractor([NUMBER, WORDS]), fetch=None)
    assert result["claims"] == 2 and result["claims_without_number_dropped"] == 0
    assert result["numeric_claims_only"] is False


def test_with_the_option_claims_in_words_are_dropped_before_they_are_stored(tmp_path):
    _store(tmp_path)
    result = run_extract(tmp_path, FakeExtractor([NUMBER, WORDS]), fetch=None, numeric_claims_only=True)
    assert result["claims"] == 1 and result["claims_without_number_dropped"] == 1
    claim, = [read_md(p) for p in (tmp_path / "claims").glob("c_*.json")]
    assert claim.finding.value == 0.82


def test_the_option_is_part_of_the_recipe_so_a_changed_setting_is_noticed():
    assert claims_signature("abc", numeric_claims_only=False) == "abc"      # nothing changes for old stores
    assert claims_signature("abc", numeric_claims_only=True) not in (None, "abc")
    assert claims_signature(None, numeric_claims_only=True) is None


class _Signed(FakeExtractor):
    def extraction_signature(self, scope, title, study_type=None):
        return "recipe-1"


def test_the_dry_run_sees_the_same_setting_as_the_run(tmp_path):
    _store(tmp_path)
    run_extract(tmp_path, _Signed([NUMBER, WORDS]), fetch=None, numeric_claims_only=True)
    same = plan_extract(tmp_path, _Signed([NUMBER]), numeric_claims_only=True)
    other = plan_extract(tmp_path, _Signed([NUMBER]), numeric_claims_only=False, reextract_outdated=True)
    assert same["up_to_date"] == 1 and same["would_extract"] == []
    assert len(other["would_extract"]) == 1
