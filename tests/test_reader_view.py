"""The dashboard's Simple view: what a reader who is not running the project sees."""
import json
import re
import shutil

import pytest

from living_evidence.tools.dashboard.build import assemble_payload, build_dashboard
from living_evidence.tools.dashboard.networks import data_networks
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.synthesis.profile import load_profile
from living_evidence.tools.synthesis.synthesize import run_synthesis
from tests.test_dashboard_synthesis import _page_harness
from tests.test_synthesis_run import VOCAB, _Store

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
GO = """
const all=()=>walk(byId.main,[]), rows=()=>all().filter(n=>(n.className||"").split(" ").includes("qrow"));
const open=i=>rows()[i].onclick({preventDefault(){}});
const box=c=>{const n=all().find(n=>(n.className||"").split(" ").includes(c));return n?text(n):null;};
"""


@pytest.fixture
def store(tmp_path):
    s = _Store(tmp_path / "store")
    for i, (design, source) in enumerate((("cohort", "TriNetX Research Network"), (None, "Global Collaborative Network"),
                                          ("cohort", "Danish registers"), ("cohort", "Clalit")), 1):
        s.study(f"s_{i}")
        path = s.root / "studies" / f"s_{i}.json"
        study = read_node(path)
        write_node(study.model_copy(update={"study_class": "observational", "study_design": design,
                                            "year": 2023 + i, "identifiers": {"pmid": str(i)}}), path)
        cid = f"c_{i}"
        s.finding(cid, f"s_{i}", effect="OR" if i == 3 else "HR", value=(0.8, 1.2, 0.5, 0.9)[i - 1],
                  ci=(0.4, 1.9), source=source, label={"adjustment": "unclear"} if i == 1 else {})
    s.finding("c_1b", "s_1", value=0.61, ci=(0.5, 0.9), source="TriNetX", label={"analysis_type": "sensitivity"})
    (s.root / "first-authors.json").write_text(json.dumps({"source": "PubMed", "authors": {
        "1": "Zeta", "2": "Beta", "3": "Gamma", "4": "Alpha"}}))
    (s.root / "fidelity").mkdir()
    (s.root / "fidelity" / "map.json").write_text(json.dumps({"studies": [
        {"study_id": "s_1", "verdict": "overclaim", "headline_claims": []},
        {"study_id": "s_2", "verdict": "supported", "headline_claims": []}]}))
    run_synthesis(s.root, load_profile(), VOCAB)
    build_dashboard(s.root)
    return s.root


@pytest.fixture
def page(tmp_path, store):
    html = (store / "dashboard.html").read_text(encoding="utf-8")
    return lambda body, view=None: _page_harness(tmp_path, html, GO + body, view)


@needs_node
def test_a_first_visit_opens_the_simple_list_of_questions(page):
    out = page("byId.nav.children[1].onclick();console.log(JSON.stringify({rows:rows().map(text),t:text(byId.main)}));")
    assert len(out["rows"]) == 1
    assert "Thyroid cancer: GLP-1 receptor agonists compared with DPP-4 inhibitors" in out["rows"][0]
    assert "4 studies" in out["rows"][0] and "0.80 to 1.20" in out["rows"][0]
    assert "Drug detail" not in out["t"]                      # the Detailed controls


@needs_node
def test_a_question_says_what_it_is_and_what_to_mind_before_the_numbers(page):
    out = page("""byId.nav.children[1].onclick();open(0);
console.log(JSON.stringify({t:text(byId.main),facts:box("facts"),mind:box("mind"),
 names:all().filter(n=>n.className==="who").map(text)}));""")
    assert "New thyroid cancer in people with type 2 diabetes" in out["t"]
    assert "4 studies" in out["facts"] and "published 2024 to 2027" in out["facts"]
    assert "All observational" in out["facts"] and "design not recorded for 1" in out["facts"]
    assert "0.80 to 1.20" in out["facts"] and "3 studies" in out["facts"] and "odds ratio, 0.50" in out["facts"]
    assert "2 of the 4 studies use TriNetX" in out["mind"]
    assert "Gamma 2026 reports an odds ratio" in out["mind"]
    assert "Adjustment is unclear in 1 study" in out["mind"] and "Zeta 2024" in out["mind"]
    assert "Zeta 2024 claims more" in out["mind"] and "Beta" not in out["mind"].split("abstract")[1]
    assert out["t"].index("Before you rely on this") < out["t"].index("0.40 to 1.90")
    assert [n.split()[0] for n in out["names"]] == ["Alpha", "Beta", "Zeta", "Gamma"]     # each ratio kind apart
    assert "Results are not combined" in out["t"]


@needs_node
def test_other_analyses_and_the_rules_are_one_step_away(page):
    out = page("""byId.nav.children[1].onclick();open(0);
const folds=all().filter(n=>n.tag==="details").map(n=>[text(n.children[0]),text(n),!!n.open]);console.log(JSON.stringify(folds));""")
    folds = {name: (body, is_open) for name, body, is_open in out}
    assert "HR 0.61" in folds["Other analyses from these studies"][0]
    assert not folds["Other analyses from these studies"][1]
    assert "main analysis over" in folds["How the main estimates were chosen"][0]


@needs_node
def test_an_estimate_opens_the_finding_behind_it(page):
    out = page("""byId.nav.children[1].onclick();open(0);
all().find(n=>(n.className||"").includes("estimate-link")).onclick({preventDefault(){}});
console.log(JSON.stringify(text(byId.main)));""")
    assert "The finding behind this estimate" in out


@needs_node
def test_the_switch_changes_the_view_and_is_remembered(page):
    out = page("""byId.nav.children[1].onclick();
const press=t=>walk(byId.view,[]).find(n=>n.tag==="button"&&n.textContent===t).onclick();
press("Detailed");const d=text(byId.main);const kept=chosen;press("Simple");
console.log(JSON.stringify([d,kept,text(byId.main),chosen]));""")
    assert "Drug detail" in out[0] and out[1] == "detailed"
    assert "Drug detail" not in out[2] and out[3] == "simple"


@needs_node
def test_no_study_is_counted_for_or_against(page):
    out = page("byId.nav.children[1].onclick();open(0);console.log(JSON.stringify(text(byId.main)));")
    assert not re.search(r"\d+ (of \d+ )?stud(y|ies) (favou?r|support|show)", out)


def test_a_reviewed_abstract_is_no_longer_a_warning_unless_flagged(store):
    from living_evidence.tools.review.abstract import record_abstract_review
    assert assemble_payload(store)["abstract_checks"]["s_1"]["mind"]
    record_abstract_review(store, "s_1", reviewed=True, note="fine")
    assert not assemble_payload(store)["abstract_checks"]["s_1"]["mind"]
    record_abstract_review(store, "s_1", flagged=True, note="no")
    assert assemble_payload(store)["abstract_checks"]["s_1"]["mind"]


@pytest.mark.parametrize("text, networks", [
    ("TriNetX U.S. Collaborative Network", ["TriNetX"]), ("Global Collaborative Network", ["TriNetX"]),
    ("Optum Research Database (ORD)", ["Optum"]), ("Medicare and Optum Labs Data Warehouse", ["Medicare", "Optum"]),
    ("IBM-MarketScan", ["MarketScan"]), ("U.K. Clinical Practice Research Datalink (CPRD)", ["CPRD"]),
    ("Danish nationwide registries", ["the Danish registers"]), ("a single hospital", []), (None, [])])
def test_the_same_database_under_different_names(text, networks):
    assert data_networks(text) == networks
