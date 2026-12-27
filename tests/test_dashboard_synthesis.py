"""The dashboard's synthesis view, and the tabs it replaces."""
import json
import re
import shutil
import subprocess

import pytest

from living_evidence.tools.dashboard.build import build_dashboard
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


def test_a_store_with_a_synthesis_gets_the_synthesis_view(tmp_path):
    store = _store(tmp_path, with_synthesis=True)
    result = build_dashboard(store)
    assert result["tabs"] == ["overview", "synthesis"]
    html = (store / "dashboard.html").read_text(encoding="utf-8")
    assert "Thyroid cancer (new cancer)" in html and "TriNetX" in html
    assert result["counts"]["synthesis_questions"] == 1


def test_a_store_without_one_keeps_the_old_tabs_minus_distance(tmp_path):
    store = _store(tmp_path, with_synthesis=False)
    assert build_dashboard(store)["tabs"] == ["overview", "comparisons", "questions"]


def test_the_distance_tab_is_gone_from_the_page(tmp_path):
    store = _store(tmp_path, with_synthesis=True)
    build_dashboard(store)
    assert "Advanced distance" not in (store / "dashboard.html").read_text(encoding="utf-8")


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("with_synthesis", [True, False])
def test_the_page_script_runs_and_renders_every_tab(tmp_path, with_synthesis):
    """Run the page's own script against a minimal stand-in for the browser, and
    click through every tab: a script error on any tab fails the test."""
    store = _store(tmp_path, with_synthesis=with_synthesis)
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
    expected = ["Overview", "Questions"] if with_synthesis else [
        "Overview", "Evidence comparisons", "Canonical Questions"]
    assert out["tabs"] == expected and out["clicked"] == len(expected)


def _rich_synthesis():
    """Two comparators, a tirzepatide question, secondary estimates and bins."""
    data = json.loads(json.dumps(SYNTHESIS))
    data["labels"]["class"].update({"A10BK": "SGLT2 inhibitors", "tirzepatide": "Tirzepatide"})
    base = data["questions"][0]

    def question(qid, index_class, comparator_class, study_id, claim_id):
        q = json.loads(json.dumps(base))
        q["id"] = qid
        q["key"].update(index_class=index_class, comparator_class=comparator_class)
        q["studies"][0].update(study_id=study_id, other_measures=["c_rd"],
                               direction_unknown=["c_unknown"], in_words=["c_words"])
        q["studies"][0]["picks"] = [{"family": "HR", "primary": claim_id,
                                     "decided_by": "analysis_type", "single_drug_estimate": True,
                                     "narrower_outcome": "Medullary thyroid carcinoma",
                                     "secondary": ["c_1"]}]
        return q

    data["questions"] += [question("q_2", "A10BJ", "A10BK", "s_2", "c_2"),
                          question("q_3", "tirzepatide", "A10BH", "s_3", "c_3")]
    for claim_id in ("c_2", "c_3"):
        data["estimates"][claim_id] = dict(
            data["estimates"]["c_1"], claim_id=claim_id, inverted=True, subdistribution=True,
            direction_source="from_study_design", index_drug="semaglutide",
            specific_outcome="Medullary thyroid carcinoma",
            analysis={"analysis_type": "main", "adjustment": "fully_adjusted"})
    data["estimates"]["c_rd"] = {"claim_id": "c_rd", "numeric": True, "family": "other",
                                 "value": None, "reported": {"effect": "RD", "value": -0.4}}
    data["estimates"]["c_unknown"] = {"claim_id": "c_unknown", "numeric": True, "family": "HR",
                                      "value": None, "reported": {"effect": "HR", "value": 1.1}}
    data["estimates"]["c_words"] = {"claim_id": "c_words", "numeric": False,
                                    "in_words": "lower risk", "labels": {"outcome": "heart failure"}}
    data["bins"] = {"outside_question": ["c_words"], "direction_unknown": ["c_unknown"]}
    return data


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_every_control_of_the_synthesis_view_works(tmp_path):
    """Change every filter, tick every switch and open every question in turn."""
    store = _store(tmp_path, with_synthesis=True)
    (store / "synthesis" / "synthesis.json").write_text(json.dumps(_rich_synthesis()),
                                                        encoding="utf-8")
    build_dashboard(store)
    html = (store / "dashboard.html").read_text(encoding="utf-8")
    data = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S).group(1)
    script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
    harness = tmp_path / "controls.js"
    harness.write_text("""
function node(tag){const n={tag,children:[],style:{},className:"",textContent:"",hidden:false,
  appendChild(c){this.children.push(c);return c;},set innerHTML(v){this.children=[];},
  get innerHTML(){return "";},setAttribute(){},addEventListener(){}};return n;}
const byId={data:{textContent:%s},nav:node("nav"),main:node("main"),hsub:node("span"),
  "incomplete-banner":node("div"),project:node("h1"),view:node("span"),workflow:node("span")};
let chosen=%s;
global.localStorage={getItem:()=>chosen,setItem:(k,v)=>{chosen=v;}};
global.document={getElementById:id=>byId[id],createElement:node,createTextNode:t=>({text:t})};
%s
function walk(n,out){if(!n||!n.children)return out;out.push(n);n.children.forEach(c=>walk(c,out));return out;}
function text(n){return (n.textContent||"")+(n.children||[]).map(text).join(" ");}
byId.nav.children[1].onclick();
let acted=0;const seen=[];
for(let i=0;i<90;i++){
  const controls=walk(byId.main,[]).filter(n=>n.onchange||n.onclick);
  if(i>=controls.length)break;
  const c=controls[i];
  if(c.tag==="select"){const options=c.children.map(o=>o.value);
    for(const v of options){c.value=v;c.onchange();acted++;seen.push(text(byId.main).slice(0,300));}}
  else if(c.onchange){c.checked=true;c.onchange();acted++;}
  else{c.onclick();acted++;}
}
// Then a known state: all comparators, tirzepatide rolled up, detail on.
Object.assign(SV,{population:"",comparator:"*",type:"",family:"",drugs:"class",outcomes:"group",
  rollup:true,detail:true,open:null});
byId.main.children=[];tabSynthesis(byId.main);
console.log(JSON.stringify({acted,final:text(byId.main)}));
""" % (json.dumps(data), json.dumps("detailed"), script), encoding="utf-8")
    run = subprocess.run(["node", str(harness)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-2500:]
    out = json.loads(run.stdout)
    assert out["acted"] >= 12
    # With the switches on, the detail a reader asks for is on the page.
    assert "single-drug estimate" in out["final"] and "direction from study design" in out["final"]
    assert "Findings that form no question" in out["final"]
    assert "all comparators combined" in out["final"] and "GLP-1 RA including tirzepatide" in out["final"]


# --- the page on real output of the synthesis step ------------------------------------------

def _page_harness(tmp_path, html, body, view="detailed"):
    """Run the page's own script in a minimal stand-in for the browser, then `body`.
    `view` is what the reader chose earlier; None for someone opening it the first time."""
    data = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S).group(1)
    script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
    harness = tmp_path / "page.js"
    harness.write_text("""
function node(tag){const n={tag,children:[],style:{},className:"",textContent:"",hidden:false,
  appendChild(c){this.children.push(c);return c;},set innerHTML(v){this.children=[];},
  get innerHTML(){return "";},setAttribute(){},addEventListener(){}};return n;}
const byId={data:{textContent:%s},nav:node("nav"),main:node("main"),hsub:node("span"),
  "incomplete-banner":node("div"),project:node("h1"),view:node("span"),workflow:node("span")};
let chosen=%s;
global.localStorage={getItem:()=>chosen,setItem:(k,v)=>{chosen=v;}};
global.document={getElementById:id=>byId[id],createElement:node,createTextNode:t=>({text:t})};
%s
function walk(n,out){if(!n||!n.children)return out;out.push(n);n.children.forEach(c=>walk(c,out));return out;}
function text(n){return (n.textContent||"")+(n.children||[]).map(text).join(" ");}
%s
""" % (json.dumps(data), json.dumps(view), script, body), encoding="utf-8")
    run = subprocess.run(["node", str(harness)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-2500:]
    return json.loads(run.stdout)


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


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_page_shows_each_ratio_type_in_its_own_section(tmp_path):
    store = _real_store(tmp_path)
    build_dashboard(store)
    out = _page_harness(tmp_path, (store / "dashboard.html").read_text(encoding="utf-8"), """
byId.nav.children[1].onclick();
const card=walk(byId.main,[]).filter(n=>n.tag==="h4").map(n=>n.textContent);
console.log(JSON.stringify({headings:card,page:text(byId.main)}));
""")
    assert out["headings"][:2] == [
        "Hazard ratios: 4 estimates from 4 studies, one per study",
        "Odds ratios: 1 estimate from 1 study, one per study"]
    assert "HR 0.80" in out["page"] and "OR 0.50" in out["page"]
    assert "narrower outcome: Medullary thyroid carcinoma" in out["page"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_rows_of_one_section_share_one_scale(tmp_path):
    store = _real_store(tmp_path)
    build_dashboard(store)
    out = _page_harness(tmp_path, (store / "dashboard.html").read_text(encoding="utf-8"), """
byId.nav.children[1].onclick();
const nulls=walk(byId.main,[]).filter(n=>n.className==="forest")
  .map(f=>f.children.find(c=>c.className==="null").style.left);
console.log(JSON.stringify({nulls}));
""")
    hazard = out["nulls"][:4]                   # the four rows of the hazard-ratio section
    assert len(set(hazard)) == 1


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_drug_switch_shows_single_drug_questions(tmp_path):
    store = _real_store(tmp_path)
    build_dashboard(store)
    out = _page_harness(tmp_path, (store / "dashboard.html").read_text(encoding="utf-8"), """
byId.nav.children[1].onclick();
const select=walk(byId.main,[]).find(n=>n.tag==="select" && n.children.some(o=>o.value==="drug"));
select.value="drug";select.onchange();
console.log(JSON.stringify({page:text(byId.main)}));
""")
    assert "semaglutide vs DPP-4 inhibitors" in out["page"]


def _drug_store(tmp_path):
    from living_evidence.tools.synthesis.codes import read_codes, write_codes
    from living_evidence.tools.synthesis.profile import load_profile
    from living_evidence.tools.synthesis.synthesize import run_synthesis
    from tests.test_synthesis_run import GLP1, SEMA, VOCAB, _Store
    s = _Store(tmp_path / "store")
    arms = [([GLP1], "GLP-1 RA use"), ([GLP1], "GLP-1 RA users"), ([SEMA, 201], "semaglutide or liraglutide"),
            ([GLP1, 205], "GLP-1 RA with metformin"), ([SEMA], "semaglutide"), ([203], "tirzepatide")]
    for n, (ids, label) in enumerate(arms):
        s.study(f"s_{n}")
        s.finding(f"c_{n}", f"s_{n}", intervention=(ids[0], label), label={})
        codes = read_codes(s.root, f"c_{n}").model_copy(deep=True)
        codes.intervention.concept_ids = ids
        write_codes(s.root, codes)
    run_synthesis(s.root, load_profile(), VOCAB)
    build_dashboard(s.root)
    return (s.root / "dashboard.html").read_text(encoding="utf-8")


_DRUGS = """
byId.nav.children[1].onclick();
const pick=name=>walk(byId.main,[]).find(n=>n.tag==="select"&&n.name===name);
const set=(name,v)=>{const s=pick(name);s.value=v;s.onchange();};
const tick=()=>walk(byId.main,[]).find(n=>n.tag==="label"&&/^ ?Also show .* not about one drug/.test(text(n)));
const shown=()=>displayedQuestions().map(m=>m.label.split(" vs ")[0].split(": ")[1]);
const headings=()=>walk(byId.main,[]).filter(n=>n.className==="grouphead").map(text);
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_individual_drugs_lists_single_drugs_and_the_rest_only_on_request(tmp_path):
    out = _page_harness(tmp_path, _drug_store(tmp_path), _DRUGS + """
const before=!!tick();
set("drugs","drug");
const alone=shown(), offer=text(tick());
const box=tick().children.find(n=>n.tag==="input");box.checked=true;box.onchange();
console.log(JSON.stringify({before,alone,offer,all:shown(),headings:headings()}));
""")
    assert out["before"] is False                      # nothing to ask in the class view
    assert out["alone"] == ["semaglutide", "Tirzepatide"]
    assert "3 questions" in out["offer"]
    # Shown last, however many studies they have, each group under its own heading.
    assert out["all"] == ["semaglutide", "Tirzepatide", "Several GLP-1 RAs combined",
                          "GLP-1 RA, drug not specified", "Biguanides (metformin) + GLP-1 RA"]
    assert out["headings"] == ["Several GLP-1 RAs combined", "GLP-1 RA, drug not specified",
                               "GLP-1 RA together with other drugs"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_exposure_filter_offers_each_drug_then_the_labelled_groups(tmp_path):
    out = _page_harness(tmp_path, _drug_store(tmp_path), _DRUGS + """
const classes=pick("exposure").children.map(o=>o.textContent);
set("exposure","tirzepatide");const one=shown();
set("drugs","drug");const reset=SV.exposure;
const options=pick("exposure").children.map(o=>o.textContent);
set("exposure","drug:semaglutide");const drug=shown();
set("exposure","group:several");const several=shown();
set("exposure","group:unspecified");const unspecified=shown();
set("exposure","group:with_other");const other=shown();
console.log(JSON.stringify({classes,one,reset,options,drug,several,unspecified,other}));
""")
    assert out["classes"] == ["All", "Biguanides (metformin) + GLP-1 RA", "GLP-1 RA", "Tirzepatide"]
    assert out["one"] == ["Tirzepatide"] and out["reset"] == ""
    assert out["options"] == ["Every single drug", "semaglutide", "Tirzepatide",
                              "Several GLP-1 RAs combined", "GLP-1 RA, drug not specified",
                              "GLP-1 RA together with other drugs"]
    assert out["drug"] == ["semaglutide"] and out["several"] == ["Several GLP-1 RAs combined"]
    assert out["unspecified"] == ["GLP-1 RA, drug not specified"]
    assert out["other"] == ["Biguanides (metformin) + GLP-1 RA"]


def _no_ratio_page(tmp_path):
    """Thyroid cancer from two studies with a ratio; breast cancer from two studies and
    adrenal cancer from one, both only with risk differences."""
    from living_evidence.tools.synthesis.profile import load_profile
    from living_evidence.tools.synthesis.synthesize import run_synthesis
    from tests.test_synthesis_run import VOCAB, _Store
    s = _Store(tmp_path / "store")
    for study_id in ("s_1", "s_2"):
        s.study(study_id)
        s.finding(f"c_hr{study_id}", study_id, label={})
        s.finding(f"c_rd{study_id}", study_id, effect="RD", value=-0.4, ci=None, label={},
                  outcome=(306,), outcome_label="breast cancer")
    s.finding("c_one", "s_1", effect="RD", value=-0.1, ci=None, label={},
              outcome=(304,), outcome_label="adrenal cancer")
    run_synthesis(s.root, load_profile(), VOCAB)
    build_dashboard(s.root)
    return (s.root / "dashboard.html").read_text(encoding="utf-8")


_NO_RATIO = """
const box=()=>walk(byId.main,[]).find(n=>n.tag==="label"&&/Show questions without a comparable ratio/.test(text(n)));
const input=()=>box().children.find(n=>n.tag==="input");
const look=()=>({head:walk(byId.main,[]).filter(n=>n.tag==="h2"||n.tag==="h3").map(text)[0],box:text(box()).trim(),
  checked:!!input().checked,disabled:!!input().disabled,line:byId.hsub.textContent,page:text(byId.main)});
const press=v=>{const i=input();i.checked=v;i.onchange();};
byId.nav.children[1].onclick();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_detailed_leaves_out_questions_without_a_ratio_until_asked(tmp_path):
    out = _page_harness(tmp_path, _no_ratio_page(tmp_path), _NO_RATIO + """
const off=look();press(true);const on=look();press(false);const again=look();
console.log(JSON.stringify({off,on,again}));
""")
    off, on = out["off"], out["on"]
    assert "(2)" in off["box"] and off["checked"] is False and off["head"] == "1 question"
    assert "Breast cancer" not in off["page"] and "Thyroid cancer" in off["page"]
    assert "1 question, 1 with findings from 2 or more studies" in off["line"]
    assert on["head"] == "3 questions" and "(2)" in on["box"] and on["checked"] is True
    assert "Breast cancer" in on["page"] and "adrenal" in on["page"]
    assert "3 questions, 2 with findings from 2 or more studies" in on["line"]
    assert out["again"] == off


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_simple_leaves_out_questions_without_a_ratio_until_asked(tmp_path):
    out = _page_harness(tmp_path, _no_ratio_page(tmp_path), _NO_RATIO + """
const off=look();press(true);const on=look();
const one=()=>walk(byId.main,[]).find(n=>n.tag==="label"&&/with one study/.test(text(n))).children.find(n=>n.tag==="input");
one().checked=true;one().onchange();const every=look();
setView("detailed");const other=look();
console.log(JSON.stringify({off,on,every,other}));
""", view="simple")
    off, on = out["off"], out["on"]
    # The one-study question stays behind its own checkbox, so one more is offered here.
    assert "(1)" in off["box"] and off["checked"] is False
    assert off["head"] == "1 question with findings from several studies"
    assert "Breast cancer" not in off["page"] and "with one study" not in off["page"]
    assert on["head"] == "2 questions with findings from several studies"
    assert "Breast cancer" in on["page"] and "Also show 1 question with one study" in on["page"]
    assert "(2)" in out["every"]["box"] and "adrenal" in out["every"]["page"].lower()
    assert out["other"]["checked"] is True              # the choice holds in both views


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a_link_to_a_question_without_a_ratio_still_opens(tmp_path):
    out = _page_harness(tmp_path, _no_ratio_page(tmp_path), """
openQuestion(readerQuestions().find(m=>m.best===0).id);
console.log(JSON.stringify({page:text(byId.main)}));
""", view="simple")
    assert "with findings from several studies" not in out["page"]


def test_a_synthesis_built_from_other_findings_is_flagged(tmp_path):
    store = _real_store(tmp_path)
    claim = store / "claims" / "c_hr1.json"
    data = json.loads(claim.read_text(encoding="utf-8"))
    data["finding"]["value"] = 0.5                          # the finding changed after synthesis
    claim.write_text(json.dumps(data), encoding="utf-8")
    result = build_dashboard(store)
    assert result["synthesis_stale"] == ["findings"]
    page = (store / "dashboard.html").read_text(encoding="utf-8")
    assert "Run Group by question again" in page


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


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_an_invalid_ratio_is_shown_as_an_invalid_value(tmp_path):
    from living_evidence.tools.synthesis.profile import load_profile
    from living_evidence.tools.synthesis.synthesize import run_synthesis
    from tests.test_synthesis_run import VOCAB, _Store
    s = _Store(tmp_path / "store")
    s.study("s_1")
    s.finding("c_ok", "s_1", value=0.8, ci=(0.6, 0.95), label={})
    s.study("s_2")
    s.finding("c_zero", "s_2", value=0.0, ci=(0.5, 0.9), label={})
    run_synthesis(s.root, load_profile(), VOCAB)
    build_dashboard(s.root)
    out = _page_harness(tmp_path, (s.root / "dashboard.html").read_text(encoding="utf-8"), """
byId.nav.children[1].onclick();
console.log(JSON.stringify({page:text(byId.main)}));
""")
    assert "Invalid value" in out["page"] and "invalid value" in out["page"]


def _traced_store(tmp_path):
    from living_evidence.tools.schema.mdio import read_node, write_node
    from living_evidence.tools.schema.models import EvidenceSpan
    from living_evidence.tools.synthesis.profile import load_profile
    from living_evidence.tools.synthesis.synthesize import run_synthesis
    from tests.test_synthesis_run import VOCAB, _Store
    s = _Store(tmp_path / "store")
    s.study("s_77")
    s.finding("c_hr1", "s_77", value=0.80, ci=(0.60, 0.95), label={})
    path = s.root / "claims" / "c_hr1.json"
    claim = read_node(path)
    write_node(claim.model_copy(update={"evidence": [EvidenceSpan(
        field="finding", quote="GLP-1 RA vs DPP-4i: HR 0.80 (0.60-0.95)", chunk_id="ch_1",
        section="## Table 2. Hazard ratios", document_sha256="d")]}), path)
    run_synthesis(s.root, load_profile(), VOCAB)
    build_dashboard(s.root)
    return s.root


_CLICK = """
byId.nav.children[1].onclick();
const link=walk(byId.main,[]).find(n=>n.className==="estimate-link");
link.onclick({preventDefault(){}});
const nodes=walk(byId.main,[]);
const study=nodes.find(n=>n.className==="study-link")||{};
console.log(JSON.stringify({page:text(byId.main),href:study.href||null,target:study.target||null}));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_clicking_an_estimate_shows_its_quote_and_source(tmp_path):
    store = _traced_store(tmp_path)
    out = _page_harness(tmp_path, (store / "dashboard.html").read_text(encoding="utf-8"), _CLICK)
    assert "GLP-1 RA vs DPP-4i: HR 0.80 (0.60-0.95)" in out["page"]
    assert "PMID 77" in out["page"] and "Table 2. Hazard ratios" in out["page"]
    # On its own the page stays free of external links; the PMID is there to look up.
    assert out["href"] is None and "Open this dashboard in the app" in out["page"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_inside_the_app_the_study_link_opens_the_study_page(tmp_path):
    store = _traced_store(tmp_path)
    html = (store / "dashboard.html").read_text(encoding="utf-8")
    out = _page_harness(tmp_path, html, 'global.location={search:"?app=/store/demo"};' + _CLICK)
    assert out["href"] == "/store/demo/studies/s_77" and out["target"] == "_top"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_inside_the_app_the_dashboard_opens_on_its_questions(tmp_path):
    store = _real_store(tmp_path)
    build_dashboard(store)
    harness_body = """
console.log(JSON.stringify({page:text(byId.main)}));
"""
    html = (store / "dashboard.html").read_text(encoding="utf-8")
    # The page reads its address when it starts, so set it before the page script runs.
    html = html.replace("<script>", '<script>global.location={search:"?app=/store/demo"};', 1)
    out = _page_harness(tmp_path, html, harness_body)
    assert "Ordered by the number of studies" in out["page"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("address", ["javascript:alert(1)", "//evil.example/store/x",
                                     "https://evil.example/store/x", "/store/demo/../../x",
                                     "/store/.."])
def test_an_app_address_that_is_not_a_project_is_ignored(tmp_path, address):
    from urllib.parse import quote
    store = _traced_store(tmp_path)
    html = (store / "dashboard.html").read_text(encoding="utf-8")
    out = _page_harness(tmp_path, html, 'global.location={search:"?app=%s"};' % quote(address, safe="")
                        + _CLICK)
    assert out["href"] is None and "Open this dashboard in the app" in out["page"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a_flagged_study_is_marked_with_its_note(tmp_path):
    from living_evidence.tools.review.abstract import record_abstract_review
    store = _real_store(tmp_path)
    record_abstract_review(store, "s_2", flagged=True, note="see <the> paper")
    build_dashboard(store)
    out = _page_harness(tmp_path, (store / "dashboard.html").read_text(encoding="utf-8"), """
byId.nav.children[1].onclick();
const marks=walk(byId.main,[]).map(n=>n.textContent).filter(t=>t&&t.startsWith("Flagged:"));
console.log(JSON.stringify(marks));
""")
    assert out and set(out) == {"Flagged: abstract no verdict — see <the> paper"}


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_an_estimate_the_paper_prints_with_two_values_names_the_other(tmp_path):
    from living_evidence.tools.claims.repeats_store import decide
    from living_evidence.tools.schema.mdio import read_node, write_node
    from living_evidence.tools.schema.models import SourceDisagreement
    store = _real_store(tmp_path)
    path = sorted((store / "claims").glob("c_*.json"))[0]
    claim = read_node(path)
    claim.finding.source_disagreement = SourceDisagreement(
        text_value="1.86 <b>", other_value=str(claim.finding.value), other_source="Table 2")
    write_node(claim, path)
    script = """
byId.nav.children[1].onclick();
console.log(JSON.stringify(walk(byId.main,[]).map(n=>n.textContent).filter(t=>t&&t.startsWith("Two values in the paper"))));
"""
    build_dashboard(store)
    assert _page_harness(tmp_path, (store / "dashboard.html").read_text(encoding="utf-8"), script) == []
    decide(store, claim.claim_id, "conflict", note="see <p. 4>")
    build_dashboard(store)
    out = _page_harness(tmp_path, (store / "dashboard.html").read_text(encoding="utf-8"), script)
    assert set(out) == {"Two values in the paper: also 1.86 <b> (text). see <p. 4>"}


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a_direction_inferred_from_other_findings_says_so(tmp_path):
    store = _store(tmp_path, with_synthesis=True)
    data = _rich_synthesis()
    for claim_id in ("c_2", "c_3"):
        data["estimates"][claim_id]["direction_source"] = "from_other_findings"
    data["counts"]["direction"] = {"from_other_findings": 7}
    (store / "synthesis" / "synthesis.json").write_text(json.dumps(data), encoding="utf-8")
    build_dashboard(store)
    out = _page_harness(tmp_path, (store / "dashboard.html").read_text(encoding="utf-8"), """
const seen=[text(byId.main)];byId.nav.children[1].onclick();
walk(byId.main,[]).filter(n=>n.tag==="tr"&&n.onclick).forEach((r,i)=>{
  walk(byId.main,[]).filter(n=>n.tag==="tr"&&n.onclick)[i].onclick();seen.push(text(byId.main));});
console.log(JSON.stringify(seen));""")
    assert "7 inferred from the study's other findings" in " ".join(out[0].split())
    assert any("direction inferred from the study's other findings" in page for page in out[1:])
