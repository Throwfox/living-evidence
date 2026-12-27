"""Reading figures and image-only tables: what is listed, what two readings have
in common, and how the result reaches the paper's text."""
import json

import pytest

from living_evidence.agent.figure_reader import DISAGREE, FigureReader, agree, numbers, render
from living_evidence.tools.extract.chunks import text_blocks
from living_evidence.tools.extract.figure_text import HEADING, readings_path
from living_evidence.tools.pipeline import extract_run, figure_run
from living_evidence.tools.sources import doi_oa, pmc_figures

JATS = b"""<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta>
<article-id pub-id-type="pmcid">PMC123</article-id><article-id pub-id-type="pmcid-ver">PMC123.1</article-id>
<article-id pub-id-type="pmid">1</article-id>
<title-group><article-title>A study</article-title></title-group></article-meta></front>
<body><sec><title>Results</title><p>The main result is in Fig. 1.</p>
<fig id="f1"><label>Fig. 1</label><caption><p>Hazard ratios by subgroup.</p></caption><graphic xlink:href="fig1.jpg"/></fig>
<table-wrap id="t1"><label>Table 1</label><caption><p>Estimates, as an image.</p></caption><graphic xlink:href="tab1"/></table-wrap>
<table-wrap id="t2"><label>Table 2</label><caption><p>A table with rows.</p></caption><table><tr><td>a</td><td>1</td></tr></table></table-wrap>
</sec></body></article>"""


def row(label, panel="", **cells):
    return {"panel": panel, "row_label": label, "cells": cells}


FOREST_A = {"kind": "forest_plot", "numbers_printed": True, "rows": [
    row("Age 35-59", "All-cause death", **{"HR (CI)": "0.625 (0.609, 0.641)", "P": "< 0.001"}),
    row("Females", "All-cause death", **{"HR (CI)": "0.522 (0.506, 0.539)", "P": "< 0.001"})]}


# --- the images a paper names --------------------------------------------------

def test_figures_and_image_only_tables_are_listed_but_not_tables_with_rows():
    listing = pmc_figures.jats_images(JATS)
    assert (listing["pmcid"], listing["version_id"]) == ("PMC123", "PMC123.1")
    assert [(i["kind"], i["label"], i["href"]) for i in listing["images"]] == [
        ("figure", "Fig. 1", "fig1.jpg"), ("table", "Table 1", "tab1")]
    assert listing["images"][0]["caption"] == "Hazard ratios by subgroup."


# --- what two readings have in common ------------------------------------------

def test_numbers_are_read_as_printed_and_a_dash_between_two_is_a_range():
    assert numbers("0.61 (95%CI, 0.42-0.89)") == ["0.61", "95", "0.42", "0.89"]
    assert numbers("RD −0.31 (−0.59, 0.06)") == ["-0.31", "-0.59", "0.06"]
    assert numbers("< 0.001") == ["0.001"] and numbers("Reference") == []


def test_identical_readings_keep_every_row():
    result = agree(FOREST_A, json.loads(json.dumps(FOREST_A)))
    assert result["status"] == "read" and len(result["rows"]) == 2 and result["disputed"] == []


def test_other_column_names_and_row_order_do_not_matter():
    b = {"rows": [row("Females", "ALL-CAUSE DEATH", estimate="0.522 (0.506, 0.539)", p_interaction="< 0.001"),
                  row("Age 35-59", "ALL-CAUSE DEATH", estimate="0.625 (0.609, 0.641)", p_interaction="< 0.001")]}
    result = agree(FOREST_A, b)
    assert [r["row_label"] for r in result["rows"]] == ["Age 35-59", "Females"] and not result["disputed"]
    assert result["rows"][0]["cells"] == FOREST_A["rows"][0]["cells"]      # reading A's wording is kept


def test_a_cell_the_readers_copied_differently_is_marked_not_shown():
    b = json.loads(json.dumps(FOREST_A))
    b["rows"][1]["cells"]["HR (CI)"] = "0.522 (0.506, 0.540)"                 # one digit apart
    result = agree(FOREST_A, b)
    females = result["rows"][1]["cells"]
    assert females == {"HR (CI)": DISAGREE, "P": "< 0.001"}
    assert result["rows"][0]["cells"]["HR (CI)"] == "0.625 (0.609, 0.641)"
    assert [d["reason"] for d in result["disputed"]] == ["a cell differs"]
    assert "0.539" not in render("Fig. 3", "caption", result["rows"])


def test_a_minus_sign_one_reader_missed_is_a_difference():
    a = {"rows": [row("5-year", RD="-0.31 (-0.59, 0.06)")]}
    b = {"rows": [row("5-year", RD="0.31 (-0.59, 0.06)")]}
    result = agree(a, b)
    assert result["status"] == "readers_disagree" and result["rows"] == []


def test_a_row_only_one_reader_has_is_left_out():
    b = {"rows": [FOREST_A["rows"][0]]}
    result = agree(FOREST_A, b)
    assert [r["row_label"] for r in result["rows"]] == ["Age 35-59"]
    assert result["disputed"][0]["reason"] == "only reader A has this row"
    extra = {"rows": FOREST_A["rows"] + [row("Males", **{"HR (CI)": "0.589 (0.572, 0.606)"})]}
    assert agree(FOREST_A, extra)["disputed"][0]["reason"] == "only reader B has this row"


def test_a_row_label_with_other_numbers_is_left_out():
    b = json.loads(json.dumps(FOREST_A))
    b["rows"][0]["row_label"] = "Age 35-69"
    result = agree(FOREST_A, b)
    assert [r["row_label"] for r in result["rows"]] == ["Females"]
    assert "row label" in result["disputed"][0]["reason"]


HR = {"No. of cases": "94 (0.42%)", "HR (95% CI)": "0.56 (0.44-0.72)"}


@pytest.mark.parametrize("label_a, label_b, more_b", [
    ("Breast cancer (n = 13 768)", "Breast cancer (n=13768)", {}),            # a thousands space
    ("Breast cancer (n = 13,768)", "Breast cancer (n=13768)", {}),
    ("GLP-1RA(+)Insulin(+)", "GLP-1RA(+)Insulin(+) vs Insulin(+)GLP-1RA(\u2013)", {}),   # digits of a name
    ("Type of SGLT-2 Inhibitor: Canagliflozin", "Canagliflozin", {}),
    ("Hazard Ratio", "HR (95% CI)", {}),
    ("Hemoglobin A1c", "Hemoglobin A\u2081c", {}),
    ("GLP-1RA(+)/insulin(-) vs GLP-1RA(-)/insulin(+)", "GLP-1RA(+)/insulin(-) (n=22572)", {}),
    ("All NSCLC (n=29,512)", "All NSCLC", {"Exposure cohort": "GLP+ =29,512"}),     # copied in another cell
])
def test_a_row_label_written_differently_does_not_drop_a_row_both_copied(label_a, label_b, more_b):
    result = agree({"rows": [row(label_a, **HR)]}, {"rows": [row(label_b, **HR, **more_b)]})
    assert result["status"] == "read" and result["disputed"] == []
    assert result["rows"] == [{"panel": "", "row_label": label_a, "cells": HR}]


@pytest.mark.parametrize("label_a, label_b", [
    ("Age 35-59", "Age 35-69"),
    ("Age 65 or over", "Age"),                       # a number only one reader copied
    ("Age", "Age 65 or over"),
    ("IL-6 inhibitors", "IL-12 inhibitors"),         # one name, two numbers
    ("BMI30", "BMI35"),
    ("Women (n = 1 200)", "Women (n = 1 300)"),
    ("Women (n = 1 200)", "Women"),                  # an unconfirmed size would be shown
])
def test_a_row_label_that_may_name_another_row_is_still_left_out(label_a, label_b):
    result = agree({"rows": [row(label_a, **HR)]}, {"rows": [row(label_b, **HR)]})
    assert result["rows"] == [] and "row label" in result["disputed"][0]["reason"]


def test_a_label_written_differently_needs_every_number_of_the_row_to_agree():
    b = {"rows": [row("SGLT-2 users", **{**HR, "HR (95% CI)": "0.56 (0.44-0.73)"})]}
    result = agree({"rows": [row("Users of inhibitors", **HR)]}, b)
    assert result["rows"] == [] and "row label" in result["disputed"][0]["reason"]


def test_no_printed_numbers_and_rows_without_numbers():
    nothing = {"kind": "forest_plot", "numbers_printed": False, "rows": []}
    described = {"rows": [row("Thyroid cancer", marker="point estimate visible")]}
    assert agree(nothing, nothing)["status"] == "no_printed_numbers"
    assert agree(described, nothing)["status"] == "no_printed_numbers"       # nothing to copy either way
    assert agree(FOREST_A, nothing)["status"] == "readers_disagree"


def test_the_block_is_one_table_for_the_chunker():
    block = render("Fig. 1", "Hazard ratios\nby subgroup.", agree(FOREST_A, FOREST_A)["rows"])
    assert block.startswith("Table read from the image of Fig. 1.") and "\n\n" not in block
    assert "Caption: Hazard ratios by subgroup." in block
    assert "All-cause death | Age 35-59 | HR (CI): 0.625 (0.609, 0.641) | P: < 0.001" in block
    assert [b.kind for b in text_blocks(f"## Results\n\nText.\n\n{HEADING}\n\n{block}")] == [
        "heading", "paragraph", "heading", "table"]
    assert render("Fig. 1", "caption", []) == ""


# --- the step -------------------------------------------------------------------

class _Web:
    """The PMC bucket: metadata and image bytes by URL."""

    def __init__(self, licence="CC BY"):
        self.licence, self.asked = licence, []

    def fetch(self, url):
        self.asked.append(url)
        if url.endswith("/metadata/PMC123.1.json"):
            return json.dumps({"pmcid": "PMC123", "license_code": self.licence}).encode()
        if url.endswith("/PMC123.1/fig1.jpg"):
            return b"image one"
        if url.endswith("/PMC123.1/tab1.jpg"):
            return b"image two"
        raise doi_oa.DoiOaNotFound(url)


class _Models:
    def __init__(self, second_reader_differs=False):
        self.calls, self.differs = [], second_reader_differs

    def post(self, _url, _headers, body):
        payload = json.loads(body)
        text = payload["messages"][1]["content"][0]["text"]
        self.calls.append((payload["model"], text.split("\n")[0]))
        assert payload["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        if "Table 1" in text:
            answer = {"kind": "table", "numbers_printed": True,
                      "rows": [row("All", **{"HR (95%CI)": "0.61 (0.42-0.89)", "P-value": "0.011"})]}
        else:
            answer = json.loads(json.dumps(FOREST_A))
            if self.differs and payload["model"] == "m/b":
                answer["rows"][1]["cells"]["HR (CI)"] = "0.522 (0.506, 0.540)"
        return json.dumps({"choices": [{"message": {"content": json.dumps(answer)}, "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": 900, "completion_tokens": 300}}).encode()


@pytest.fixture
def paper(tmp_path, monkeypatch):
    path = tmp_path / "store" / "fulltext" / "versions" / "s_1" / "extract-1.xml"
    path.parent.mkdir(parents=True)
    path.write_bytes(JATS)
    monkeypatch.setattr(figure_run, "_fulltext_studies", lambda _store: [("s_1", path, "")])
    return path


def _run(paper, models, web):
    reader = FigureReader("k", "m/a", "m/b", post=models.post, sleep=lambda _s: None)
    return figure_run.run_figures(paper.parents[3], reader, fetch=web.fetch)


def test_the_readings_are_saved_and_follow_the_paper_text(paper):
    models, web = _Models(), _Web()
    before = extract_run._read_fulltext(paper)
    result = _run(paper, models, web)
    assert (result["studies_read"], result["read"], result["rows_kept"], result["readings_made"]) == (1, 2, 3, 4)
    assert sorted(models.calls) == [("m/a", "LABEL: Fig. 1"), ("m/a", "LABEL: Table 1"),
                                    ("m/b", "LABEL: Fig. 1"), ("m/b", "LABEL: Table 1")]
    saved = json.loads(readings_path(paper).read_text())
    assert saved["pmc_version"] == "PMC123.1" and saved["license"] == "CC BY"
    assert [i["status"] for i in saved["items"]] == ["read", "read"]
    assert (paper.parents[2] / "figures" / "s_1" / "images" / "tab1.jpg").read_bytes() == b"image two"

    text = extract_run._read_fulltext(paper)
    assert text.startswith(before) and text[len(before):].startswith(f"\n\n{HEADING}\n\nTable read from the image of Fig. 1.")
    assert "All | HR (95%CI): 0.61 (0.42-0.89) | P-value: 0.011" in text
    assert [b.kind for b in text_blocks(text)][-3:] == ["heading", "table", "table"]


def test_a_second_run_asks_no_model_again(paper):
    models, web = _Models(), _Web()
    _run(paper, models, web)
    again = _run(paper, models, web)
    assert len(models.calls) == 4 and again["readings_made"] == 0 and again["readings_reused"] == 4


def test_numbers_the_readers_disagree_on_do_not_reach_the_text(paper):
    result = _run(paper, _Models(second_reader_differs=True), _Web())
    text = extract_run._read_fulltext(paper)
    assert result["rows_or_cells_disputed"] == 1 and DISAGREE in text
    assert "0.522 (0.506, 0.539)" not in text and "0.540" not in text
    assert "0.625 (0.609, 0.641)" in text


def test_a_flow_diagram_is_recorded_but_adds_no_text(paper):
    class Diagrams(_Models):
        def post(self, url, headers, body):
            reply = json.loads(super().post(url, headers, body))
            answer = json.loads(reply["choices"][0]["message"]["content"])
            if "Fig. 1" in json.loads(body)["messages"][1]["content"][0]["text"]:
                answer = {"kind": "diagram", "numbers_printed": True, "rows": [row("Matched cohort", n="2,110")]}
            reply["choices"][0]["message"]["content"] = json.dumps(answer)
            return json.dumps(reply).encode()

    result = _run(paper, Diagrams(), _Web())
    saved = json.loads(readings_path(paper).read_text())
    assert [i["status"] for i in saved["items"]] == ["diagram", "read"] and saved["items"][0]["rows"]
    assert (result["diagram"], result["read"], result["rows_kept"]) == (1, 1, 1)
    text = extract_run._read_fulltext(paper)
    assert "2,110" not in text and "Table read from the image of Table 1." in text


def test_readings_of_another_file_version_are_not_used(paper):
    _run(paper, _Models(), _Web())
    paper.write_bytes(JATS.replace(b"The main result", b"The corrected result"))
    assert HEADING not in extract_run._read_fulltext(paper)


def test_an_article_without_an_open_licence_is_not_read(paper):
    models, web = _Models(), _Web(licence="")
    result = _run(paper, models, web)
    assert models.calls == [] and result["studies_read"] == 0
    assert "licence" in next(iter(result["studies_skipped"]))
    assert not readings_path(paper).exists() and HEADING not in extract_run._read_fulltext(paper)
    assert not any("fig1" in url for url in web.asked)                    # no image was fetched


def test_the_dry_run_counts_images_without_network_or_model(paper):
    plan = figure_run.plan_figures(paper.parents[3], {"model_a": "m/a", "model_b": "m/b"})
    assert (plan["studies_with_xml"], plan["images"], plan["planned_calls"]) == (1, 2, 4)
    _run(paper, _Models(), _Web())
    plan = figure_run.plan_figures(paper.parents[3], {"model_a": "m/a", "model_b": "m/b"})
    assert (plan["already_read"], plan["planned_calls"]) == (2, 0)


# --- PDF full texts ---------------------------------------------------------------

def _pdf(*, scanned=False, panels=1) -> bytes:
    """A two-page PDF: page 1 has text, a logo, a figure of `panels` pictures and its
    caption; page 2 is text only (or one scanned picture)."""
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((60, 60), "A study of drug X. " * 3, fontsize=10)
    page.insert_textbox(fitz.Rect(60, 80, 535, 180), "Results. The main estimates are in Fig. 1. " * 8, fontsize=10)
    picture = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 400, 240), False)
    picture.set_rect(picture.irect, (200, 220, 240))
    page.insert_image(fitz.Rect(20, 20, 50, 50), pixmap=picture)                   # a logo
    width = (475 - 6 * (panels - 1)) / panels
    for n in range(panels):
        x0 = 60 + n * (width + 6)
        page.insert_image(fitz.Rect(x0, 200, x0 + width, 440), pixmap=picture, keep_proportion=False)
    page.insert_textbox(fitz.Rect(60, 450, 535, 500),
                        "Fig.\u00a01 Hazard ratios by subgroup. HR, hazard ratio.", fontsize=9)
    second = doc.new_page(width=595, height=842)
    if scanned:
        second.insert_image(second.rect, pixmap=picture, keep_proportion=False)
    else:
        second.insert_textbox(fitz.Rect(60, 60, 535, 300), "Discussion. " * 60, fontsize=10)
    return doc.tobytes()


def test_pictures_in_a_pdf_are_found_with_their_captions():
    from living_evidence.tools.sources.pdf_figures import pdf_images
    found = pdf_images(_pdf())
    assert [(i["kind"], i["label"], i["page"], i["href"]) for i in found] == [("figure", "Fig. 1", 1, "page1-image1")]
    assert found[0]["caption"].startswith("Hazard ratios by subgroup.")
    assert found[0]["image"].startswith(b"\x89PNG") and found[0]["media_type"] == "image/png"
    assert pdf_images(_pdf(), render=False)[0]["image"] is None


def test_panels_of_one_figure_are_one_picture_and_a_scanned_page_is_not_a_figure():
    from living_evidence.tools.sources.pdf_figures import pdf_images
    assert [i["label"] for i in pdf_images(_pdf(panels=2), render=False)] == ["Fig. 1"]
    assert [i["page"] for i in pdf_images(_pdf(scanned=True), render=False)] == [1]


def test_a_pdf_full_text_is_read_and_its_figures_follow_the_text(tmp_path, monkeypatch):
    path = tmp_path / "store" / "fulltext" / "versions" / "s_2" / "extract-1.pdf"
    path.parent.mkdir(parents=True)
    path.write_bytes(_pdf())
    monkeypatch.setattr(figure_run, "_fulltext_studies", lambda _store: [("s_2", path, "")])
    sent = []

    def post(_url, _headers, body):
        payload = json.loads(body)
        sent.append(payload["messages"][1]["content"])
        return json.dumps({"choices": [{"message": {"content": json.dumps(FOREST_A)}, "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": 900, "completion_tokens": 300}}).encode()

    def no_network(url):
        raise AssertionError(f"a PDF's pictures are in the file; nothing should be fetched: {url}")

    reader = FigureReader("k", "m/a", "m/b", post=post, sleep=lambda _s: None)
    before = extract_run._read_fulltext(path)
    result = figure_run.run_figures(tmp_path / "store", reader, fetch=no_network)
    assert (result["studies_read"], result["read"], result["rows_kept"]) == (1, 1, 2)
    assert sent[0][0]["text"].startswith("LABEL: Fig. 1\nCAPTION: Hazard ratios by subgroup.")
    assert sent[0][1]["image_url"]["url"].startswith("data:image/png;base64,")
    saved = json.loads(readings_path(path).read_text())
    assert saved["source_kind"] == "pdf" and saved["items"][0]["page"] == 1 and "image" not in saved["items"][0]
    assert (path.parents[2] / "figures" / "s_2" / "images" / "page1-image1.png").read_bytes().startswith(b"\x89PNG")
    text = extract_run._read_fulltext(path)
    assert text.startswith(before) and "Table read from the image of Fig. 1." in text[len(before):]
    assert "0.625 (0.609, 0.641)" in text
    plan = figure_run.plan_figures(tmp_path / "store", {"model_a": "m/a", "model_b": "m/b"})
    assert (plan["studies_with_pdf"], plan["images"], plan["already_read"]) == (1, 1, 1)


# --- PDFs a user uploaded ---------------------------------------------------------
# Filing an uploaded PDF stores its text as the full text and keeps the PDF beside
# it. The pictures are only in the PDF, so the figure step reads them from there and
# the readings follow the text.

def test_the_figures_of_an_uploaded_pdf_are_read_and_follow_its_text(tmp_path, monkeypatch):
    from living_evidence.tools.ingest.run import run_ingest
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import Study, VenueType

    doi, title = "10.1234/upload.0001", "A study of drug X and cancer in adults"
    monkeypatch.setattr(extract_run, "pdf_structured_text", lambda raw: None)   # no converter, at first
    store = tmp_path / "store"
    (store / "studies").mkdir(parents=True)
    (store / "fulltext" / "ingest").mkdir(parents=True)
    write_node(Study(study_id="s_9", venue_type=VenueType.peer_reviewed_journal,
                     identifiers={"doi": doi, "pmid": "7654321"}, title=title),
               store / "studies" / "s_9.json")
    (store / "fulltext" / "ingest" / "7654321.pdf").write_bytes(_pdf())
    paper_text = f"{title}\nDOI: {doi}\nResults. The main estimates are in Fig. 1."
    filed = run_ingest(store, pdf_to_text=lambda _path: paper_text)
    assert [m["study_id"] for m in filed["matched"]] == ["s_9"]

    fulltext = store / "fulltext"
    text_file = extract_run.local_fulltext_path(fulltext, "s_9")
    assert text_file.suffix == ".txt"
    assert extract_run.uploaded_pdf_path(fulltext, "s_9", text_file) == (
        fulltext / "ingest" / "processed" / "s_9.pdf").resolve()

    models = {"model_a": "m/a", "model_b": "m/b"}
    plan = figure_run.plan_figures(store, models)
    assert (plan["studies_with_pdf"], plan["studies_with_uploaded_pdf"], plan["images"]) == (1, 1, 1)
    assert plan["studies_skipped"] == {}

    def post(_url, _headers, body):
        assert json.loads(body)["messages"][1]["content"][1]["image_url"]["url"].startswith(
            "data:image/png;base64,")
        return json.dumps({"choices": [{"message": {"content": json.dumps(FOREST_A)}, "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": 900, "completion_tokens": 300}}).encode()

    def no_network(url):
        raise AssertionError(f"an uploaded PDF's pictures are in the file: {url}")

    reader = FigureReader("k", "m/a", "m/b", post=post, sleep=lambda _s: None)
    result = figure_run.run_figures(store, reader, fetch=no_network)
    assert (result["studies_read"], result["read"], result["rows_kept"]) == (1, 1, 2)
    saved = json.loads(readings_path(text_file).read_text())
    assert saved["source_file"] == text_file.name and saved["source_kind"] == "pdf"
    assert saved["pictures_file"] == "s_9.pdf" and len(saved["pictures_sha256"]) == 64

    # The paper's own text is rebuilt from the uploaded PDF where that works, and is
    # the stored text otherwise (as so far in this test); the figure readings follow
    # either one.
    text = extract_run.local_fulltext(fulltext, "s_9")
    assert text.startswith(paper_text)
    assert "Table read from the image of Fig. 1." in text and "0.625 (0.609, 0.641)" in text
    monkeypatch.setattr(extract_run, "pdf_structured_text",
                        lambda raw: ("## Results\n\nRebuilt from the uploaded PDF.\n", {"pages": 2}))
    text = extract_run.local_fulltext(fulltext, "s_9")
    assert text.startswith("## Results\n\nRebuilt from the uploaded PDF.")
    assert "Table read from the image of Fig. 1." in text and paper_text not in text
    assert figure_run.plan_figures(store, models)["already_read"] == 1


def test_a_plain_text_full_text_without_an_uploaded_pdf_is_still_skipped(tmp_path):
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import Study, VenueType

    store = tmp_path / "store"
    (store / "studies").mkdir(parents=True)
    (store / "fulltext").mkdir(parents=True)
    write_node(Study(study_id="s_8", venue_type=VenueType.peer_reviewed_journal,
                     identifiers={"pmid": "1111111"}, title="Typed notes"),
               store / "studies" / "s_8.json")
    (store / "fulltext" / "s_8.txt").write_text("Typed notes. PMID: 1111111. Some text.", encoding="utf-8")
    plan = figure_run.plan_figures(store, {"model_a": "m/a", "model_b": "m/b"})
    assert plan["studies_skipped"] == {"full text is txt": 1} and plan["images"] == 0


def test_saved_readings_are_compared_again_without_a_model_or_the_network(paper):
    _run(paper, _Models(), _Web())
    saved = json.loads(readings_path(paper).read_text())
    text = saved["text"]
    figure = saved["items"][0]
    figure["readings"]["a"]["answer"]["rows"][0]["row_label"] = "Users of GLP-1"
    figure["readings"]["b"]["answer"]["rows"][0]["row_label"] = "Users"
    figure.update(rows=[figure["rows"][1]], disputed=[{"reason": "dropped by an earlier version"}])
    saved["text"] = "an earlier version's text"
    readings_path(paper).write_text(json.dumps(saved))
    store = paper.parents[3]

    planned = figure_run.recompare_figures(store, dry_run=True)
    assert planned["studies_changed"] == 1 and planned["studies"][0]["rows_added"] == 1
    assert json.loads(readings_path(paper).read_text()) == saved              # a dry run writes nothing

    done = figure_run.recompare_figures(store)
    after = json.loads(readings_path(paper).read_text())
    assert done["studies_changed"] == 1 and len(after["items"][0]["rows"]) == 2
    assert after["text"] == text.replace("Age 35-59", "Users of GLP-1")
    assert after["items"][0]["readings"] == figure["readings"]
    assert figure_run.recompare_figures(store)["studies_changed"] == 0


def test_only_the_named_studies_are_compared_again(paper):
    _run(paper, _Models(), _Web())
    saved = json.loads(readings_path(paper).read_text())
    saved["text"] = "old"
    readings_path(paper).write_text(json.dumps(saved))
    assert figure_run.recompare_figures(paper.parents[3], study_ids=["s_other"])["studies_changed"] == 0
    assert figure_run.recompare_figures(paper.parents[3], study_ids=["s_1"])["studies_changed"] == 1


def test_the_recompare_command_needs_no_key_and_calls_nothing(paper, tmp_path, capsys):
    from living_evidence.tools.schema.cli import main
    _run(paper, _Models(), _Web())
    capsys.readouterr()
    store, config = str(paper.parents[3]), str(tmp_path / "none.json")
    assert main(["read-figures", "--store", store, "--config", config, "--recompare", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["studies_changed"] == 0
    assert main(["read-figures", "--store", store, "--config", config, "--study-id", "s_1"]) == 1
