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
    monkeypatch.setattr(figure_run, "_xml_studies", lambda _store: [("s_1", path, "")])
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
