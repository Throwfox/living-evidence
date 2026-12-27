"""Building dashboard.html: from a project's question groups, or the older page without them."""
import json
import re
import shutil
import subprocess

import pytest

from living_evidence.tools.dashboard.build import build_dashboard
from living_evidence.tools.dashboard.model import build_model
from living_evidence.tools.dashboard.render import AppLinks, Pages, read_model
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Study

SYNTHESIS = {
    "generated": "2026-12-01T00:00:00Z",
    "profile": {"name": "diabetes-drugs-cancer", "title": "t", "index": "GLP-1 RA",
                "rollups": [{"key": "glp1_incl_tirzepatide",
                             "label": "GLP-1 RA including tirzepatide",
                             "members": ["A10BJ", "tirzepatide"]}]},
    "vocabulary_release": "test",
    "labels": {"population": {"t2d": "Type 2 diabetes"},
               "class": {"A10BJ": "GLP-1 analogues", "A10BH": "DPP-4 inhibitors"},
               "outcome": {"thyroid": "Thyroid cancer"},
               "outcome_type": {"new": "new cancer"}},
    "composites": {},
    "questions": [{
        "id": "q_1",
        "key": {"population": "t2d", "index_class": "A10BJ", "comparator_class": "A10BH",
                "outcome": "thyroid", "outcome_type": "new"},
        "label": "Type 2 diabetes: GLP-1 analogues vs DPP-4 inhibitors, Thyroid cancer (new cancer)",
        "n_studies": 1, "n_with_ratio": 1, "by_family": {"HR": 1},
        "studies": [{"study_id": "s_1", "title": "A cohort study", "year": 2025, "pmid": "1",
                     "data_source": "TriNetX",
                     "picks": [{"family": "HR", "primary": "c_1", "decided_by": "analysis_type",
                                "single_drug_estimate": False, "narrower_outcome": None,
                                "secondary": []}],
                     "other_measures": [], "direction_unknown": [], "in_words": []}],
    }],
    "estimates": {"c_1": {"claim_id": "c_1", "study_id": "s_1", "numeric": True, "family": "HR",
                          "value": 0.8, "interval": [0.6, 0.95], "inverted": False,
                          "direction_source": "wording", "bin": None,
                          "reported": {"effect": "HR", "value": 0.8, "interval": [0.6, 0.95]}}},
    "bins": {"outside_question": [], "direction_unknown": []},
    "counts": {"findings": 1, "studies": 1, "in_questions": 1, "questions": 1,
               "multi_study_questions": 0, "questions_with_two_ratios": 0, "binned": {},
               "direction": {"wording": 1}},
}


def _store(tmp_path, *, with_synthesis):
    store = tmp_path / "store"
    for name in ("studies", "claims", "canonical_question"):
        (store / name).mkdir(parents=True)
    write_node(Study(study_id="s_1", venue_type="peer-reviewed-journal", title="A cohort study"),
               store / "studies" / "s_1.json")
    if with_synthesis:
        (store / "synthesis").mkdir()
        (store / "synthesis" / "synthesis.json").write_text(json.dumps(SYNTHESIS), encoding="utf-8")
    return store


def test_a_store_with_question_groups_gets_the_question_pages(tmp_path):
    store = _store(tmp_path, with_synthesis=True)
    result = build_dashboard(store)
    assert result["tabs"] == ["questions"] and result["counts"]["synthesis_questions"] == 1
    question = read_model(store / "dashboard.html")["questions"][0]
    assert question["title"] == "Thyroid cancer with GLP-1 analogues vs DPP-4 inhibitors" and question["type"] == "New cancer"
    # Its finding is not in the store (any more): the page is drawn without it.
    assert question["n_studies"] == 1 and question["kinds"] == {} and question["rows"] == []


def test_a_store_without_one_keeps_the_old_tabs_minus_distance(tmp_path):
    store = _store(tmp_path, with_synthesis=False)
    assert build_dashboard(store)["tabs"] == ["overview", "comparisons", "questions"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_older_page_runs_and_renders_every_tab(tmp_path):
    """Run the page's own script against a minimal stand-in for the browser, and
    click through every tab: a script error on any tab fails the test."""
    store = _store(tmp_path, with_synthesis=False)
    build_dashboard(store)
    html = (store / "dashboard.html").read_text(encoding="utf-8")
    data = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S).group(1)
    script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
    harness = tmp_path / "run.js"
    harness.write_text("""
function node(tag){const n={tag,children:[],style:{},className:"",textContent:"",hidden:false,
  appendChild(c){this.children.push(c);return c;},set innerHTML(v){this.children=[];},
  get innerHTML(){return "";},setAttribute(){},addEventListener(){},
  get value(){return this._v||"";},set value(v){this._v=v;}};return n;}
const byId={data:{textContent:%s},nav:node("nav"),main:node("main"),hsub:node("span"),
  "incomplete-banner":node("div"),project:node("h1"),view:node("span"),workflow:node("span")};
let chosen=%s;
global.localStorage={getItem:()=>chosen,setItem:(k,v)=>{chosen=v;}};
global.document={getElementById:id=>byId[id],createElement:node,createTextNode:t=>({text:t})};
%s
let clicked=0;
for(const button of byId.nav.children){button.onclick();clicked++;}
function text(n){return (n.textContent||"")+(n.children||[]).map(text).join(" ");}
console.log(JSON.stringify({tabs:byId.nav.children.map(b=>b.textContent),clicked,
  last:text(byId.main).slice(0,4000)}));
""" % (json.dumps(data), json.dumps("detailed"), script), encoding="utf-8")
    run = subprocess.run(["node", str(harness)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-2000:]
    out = json.loads(run.stdout)
    expected = ["Overview", "Evidence comparisons", "Canonical Questions"]
    assert out["tabs"] == expected and out["clicked"] == len(expected)


def _real_store(tmp_path):
    from living_evidence.tools.synthesis.profile import load_profile
    from living_evidence.tools.synthesis.synthesize import run_synthesis
    from tests.test_synthesis_run import DPP4, GLP1, SEMA, VOCAB, _Store
    s = _Store(tmp_path / "store")
    for study_id in ("s_1", "s_2", "s_3", "s_4"):
        s.study(study_id)
    s.finding("c_hr1", "s_1", value=0.80, ci=(0.60, 0.95), label={})
    s.finding("c_or1", "s_1", effect="OR", value=0.50, ci=(0.30, 0.80), label={})
    s.finding("c_hr2", "s_2", value=1.20, ci=(0.90, 1.60), label={})
    s.finding("c_hr3", "s_3", value=3.00, ci=(1.50, 6.00), label={})
    s.finding("c_mtc", "s_4", outcome=(303,), outcome_label="medullary thyroid carcinoma",
              value=0.70, ci=(0.50, 0.90), label={})
    s.finding("c_sema", "s_4", intervention=(SEMA, "semaglutide"), value=0.60, ci=(0.40, 0.90),
              label={"analysis_type": "sensitivity"})
    run_synthesis(s.root, load_profile(), VOCAB)
    return s.root


def test_a_synthesis_built_from_other_findings_is_flagged(tmp_path):
    store = _real_store(tmp_path)
    claim = store / "claims" / "c_hr1.json"
    data = json.loads(claim.read_text(encoding="utf-8"))
    data["finding"]["value"] = 0.5                          # the finding changed after synthesis
    claim.write_text(json.dumps(data), encoding="utf-8")
    result = build_dashboard(store)
    assert result["synthesis_stale"] == ["findings"]
    page = (store / "dashboard.html").read_text(encoding="utf-8")
    assert "The project changed after these questions were grouped" in page


def test_codes_and_labels_changed_after_the_synthesis_are_flagged(tmp_path):
    store = _real_store(tmp_path)
    for folder in ("standard_codes", "estimate_labels"):
        path = store / folder / "c_hr1.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["reviewed"] = True
        path.write_text(json.dumps(data), encoding="utf-8")
    assert build_dashboard(store)["synthesis_stale"] == ["codes", "labels"]


def test_file_times_alone_do_not_make_a_synthesis_stale(tmp_path):
    """Copying or importing a store rewrites every file; only content counts."""
    import os
    store = _real_store(tmp_path)
    os.utime(store / "synthesis" / "synthesis.json", (1_000_000_000, 1_000_000_000))
    assert build_dashboard(store).get("synthesis_stale") is None


def test_a_fresh_synthesis_is_not_flagged(tmp_path):
    store = _real_store(tmp_path)
    assert build_dashboard(store).get("synthesis_stale") is None



# --- what an estimate says about itself ------------------------------------------------------

def _page(store, outcome="Thyroid cancer", **kw):
    """The question about an outcome, as the app shows it."""
    model = build_model(store)
    question = next(q for q in model["questions"] if q["outcome"] == outcome and q["level"] == "class")
    html = Pages(model, "internal", marks={}, **kw).question(question, AppLinks("demo"))
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S)
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_a_pick_for_a_narrower_outcome_or_one_drug_says_so(tmp_path):
    page = _page(_real_store(tmp_path))
    assert "This study counts medullary thyroid carcinoma only." in page
    assert "HR 0.80" in page and "OR 0.50" in page and "Single drug: semaglutide" in page


def test_an_impossible_ratio_is_named_and_not_drawn(tmp_path):
    from living_evidence.tools.synthesis.profile import load_profile
    from living_evidence.tools.synthesis.synthesize import run_synthesis
    from tests.test_synthesis_run import VOCAB, _Store
    s = _Store(tmp_path / "store")
    s.study("s_1")
    s.finding("c_ok", "s_1", value=0.8, ci=(0.6, 0.95), label={})
    s.study("s_2")
    s.finding("c_zero", "s_2", value=0.0, ci=(0.5, 0.9), label={})
    run_synthesis(s.root, load_profile(), VOCAB)
    assert "The number printed cannot be a ratio (zero or below)." in _page(s.root)


def test_an_estimate_the_paper_prints_with_two_values_names_the_other(tmp_path):
    from living_evidence.tools.claims.repeats_store import decide
    from living_evidence.tools.schema.mdio import read_node, write_node
    from living_evidence.tools.schema.models import SourceDisagreement
    from living_evidence.tools.dashboard.public import public_model
    store = _real_store(tmp_path)
    path = store / "claims" / "c_hr1.json"
    claim = read_node(path)
    claim.finding.source_disagreement = SourceDisagreement(
        text_value="1.86 <b>", other_value=str(claim.finding.value), other_source="Table 2")
    write_node(claim, path)
    assert "1.86" not in _page(store)
    decide(store, claim.claim_id, "conflict", note="see <p. 4>")
    page = _page(store)
    assert "Values differ in paper" in page and "1.86 &lt;b&gt;" in page and "On the second value: see &lt;p. 4&gt;" in page
    # The public site names the second value too, without the note a person wrote.
    assert "see <p. 4>" not in json.dumps(public_model(build_model(store)))
    assert "1.86 <b>" in json.dumps(public_model(build_model(store)))


def test_a_direction_that_was_worked_out_says_how(tmp_path):
    store = _store(tmp_path, with_synthesis=True)
    data = json.loads(json.dumps(SYNTHESIS))
    from living_evidence.tools.schema.models import Claim, Facet, Finding
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO", intervention=Facet(label="GLP-1 RA"), comparator=Facet(label="DPP-4i"),
                     outcome=Facet(label="thyroid cancer"), population=Facet(label="adults"),
                     finding=Finding(effect="HR", value=0.8, ci=[0.6, 0.95])), store / "claims" / "c_1.json")
    data["estimates"]["c_1"]["direction_source"] = "from_other_findings"
    (store / "synthesis" / "synthesis.json").write_text(json.dumps(data), encoding="utf-8")
    page = _page(store)
    assert "Direction inferred" in page and "which group comes first is taken from the study’s other results" in page
