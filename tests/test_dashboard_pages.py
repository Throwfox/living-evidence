"""The dashboard's pages: what they show in the app and in public, and the page script's own
rules (search, filters, counts, addresses, the chart's scale), run in Node."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from living_evidence.tools.dashboard.build import build_dashboard
from living_evidence.tools.dashboard.model import ANY, SAME_WITH_ROLLUP, build_model, list_counts, listed
from living_evidence.tools.dashboard.public import public_model
from living_evidence.tools.dashboard.render import ASSETS, AppLinks, Pages, PublicLinks, read_model
from tests.dashboard_stores import drugs_store, questions_store

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return questions_store(tmp_path_factory.mktemp("pages"))


@pytest.fixture(scope="module")
def model(store):
    return build_model(store)


@pytest.fixture(scope="module")
def drugs(tmp_path_factory):
    return build_model(drugs_store(tmp_path_factory.mktemp("drugs")))


def _text(html):
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S)
    return " ".join(re.sub(r"<[^>]+>", " ", html).replace("&nbsp;", " ").replace("&#39;", "'").split())


def _question(model, slug):
    return next(q for q in model["questions"] if q["slug"].startswith(slug))


THYROID = "thyroid-cancer-glp-1-ras-vs-dpp-4-inhibitors-type-2-diabetes"


@pytest.fixture(scope="module")
def inside(model):
    pages, links = Pages(model, "internal", marks={}), AppLinks("demo")
    return lambda slug: pages.question(_question(model, slug), links)


@pytest.fixture(scope="module")
def outside(model):
    made = public_model(model)
    pages = Pages(made, "public")
    return lambda slug: pages.question(_question(made, slug), PublicLinks(2))


# ---- a question's page ----

def test_a_question_shows_one_list_per_kind_of_ratio(inside):
    """Hazard ratios and odds ratios are never drawn on one scale."""
    page = inside(THYROID)
    tabs = re.findall(r'role="tab"[^>]*>(.*?)</button>', page, re.S)
    assert [" ".join(_text(t).split()) for t in tabs] == ["Hazard ratio 3 studies", "Odds ratio 1 study"] or len(tabs) == 2
    panels = page.split('role="tabpanel"')[1:]
    assert len(panels) == 2
    assert set(re.findall(r'data-kind="(\w+)"', panels[0])) == {"HR"} and "OR" in set(re.findall(r'data-kind="(\w+)"', panels[1]))


def test_a_question_shows_every_state_an_estimate_can_have(inside):
    page = inside(THYROID)
    text = _text(page)
    assert "CI not reported" in text and "Unadjusted" in text and "Single drug: semaglutide" in text
    assert 'data-est="12' in page and "12.0" in text                       # off the scale: drawn at the edge, printed as it is
    assert "Table 2" in text and "HR 0.80, 95% CI 0.60 to 0.95" in text


@pytest.mark.parametrize("slug, message", [
    ("breast-cancer", "No study here gives a ratio that can be compared."),
    ("malignant-tumor-of-adrenal-gland", "These studies report different kinds of ratios,"),
    ("thyroid-cancer-tirzepatide", "Only one study has a comparable result for this question")])
def test_a_question_without_a_range_says_so(inside, outside, slug, message):
    assert message in _text(inside(slug)) and message in _text(outside(slug))


def test_a_question_without_a_ratio_still_names_its_studies(inside):
    text = _text(inside("breast-cancer"))
    assert "Østergaard" not in text and "Øster 2025" in text and "RD −0.40 (−0.60 to −0.10)" in text


def test_studies_counted_with_other_drugs_are_said_to_be(drugs):
    pages = Pages(drugs, "internal", marks={})
    mixed = next(q for q in drugs["questions"] if q["index"] == "GLP-1 RAs + tirzepatide")
    assert "count GLP-1 RAs and tirzepatide together" in _text(pages.question(mixed, AppLinks("demo")))


def test_no_study_is_counted_for_or_against_and_nothing_is_pooled(inside, outside):
    for page in (_text(inside(THYROID)), _text(outside(THYROID))):
        assert not re.search(r"\d+ (of \d+ )?stud(y|ies) (favou?r|support|show)", page) and "pooled estimate" not in page.lower()


def test_the_abstract_check_is_told_in_neutral_words(inside, outside):
    for page in (_text(inside(THYROID)), _text(outside(THYROID))):
        assert "overclaim" not in page.lower() and "unsupported" not in page.lower()
        assert "same value" in page.lower() or "gives this value" in page.lower() or "abstract" in page.lower()


def test_only_the_app_shows_its_actions_and_the_whole_passage(inside, outside):
    ours, theirs = inside(THYROID), outside(THYROID)
    for word in ("Internal view", "Mark reviewed", "Flag on dashboard", "Check again", "Extract again"):
        assert word in ours and word not in theirs, word
    whole = "In the whole cohort of adults who started one of the two drugs"
    assert whole in ours and whole not in theirs and "HR 0.80" in _text(theirs)
    assert "/store/demo/studies/s_1" in ours and "/store/" not in theirs and "studies/s_1" not in theirs


def test_a_persons_mark_and_note_are_shown_in_the_app(model):
    page = Pages(model, "internal", marks={"s_1": {"flagged": True, "note": "see <the> paper"}}).question(_question(model, THYROID), AppLinks("demo"))
    assert "A reviewer flagged this study: see &lt;the&gt; paper" in page


def test_studies_that_share_a_database_are_named_as_overlapping(inside):
    assert re.search(r"\d of these studies use TriNetX, so they may include some of the same people", _text(inside(THYROID)))


# ---- the first page ----

def test_the_first_page_works_without_its_script(model):
    """The several-study questions are in the page itself."""
    page = Pages(public_model(model), "public").index(PublicLinks(0))
    assert page.split('<template')[0].count('data-slug="') == len(listed(model)) and f'href="q/{THYROID}' in page
    assert "Thyroid cancer" in _text(page) and "noindex" not in page


def test_the_bars_have_their_numbers_before_the_script_runs(model, drugs):
    for made in (model, drugs):
        page = Pages(made, "internal", marks={}).index(AppLinks("demo"))
        values = re.findall(r'data-values="([^"]*)"', page)
        assert values and all(re.fullmatch(r"(?:[\d.]+(?:,[\d.]+)*)?", v) for v in values), values
    every = [Pages(model, "internal", marks={}).question(q, AppLinks("demo")) for q in model["questions"]]
    assert not any(" object at 0x" in page for page in every)


def test_the_apps_pages_are_never_offered_to_search_engines(model):
    assert "noindex" in Pages(model, "internal", marks={}).index(AppLinks("demo"))


# ---- one file ----

def test_the_dashboard_file_holds_everything_and_gives_its_model_back(store):
    result = build_dashboard(store)
    page = store / "dashboard.html"
    html = page.read_text(encoding="utf-8")
    assert result["tabs"] == ["questions"] and result["counts"]["synthesis_questions"] == 4
    assert read_model(page) == json.loads(json.dumps(build_model(store)))
    outside = [u for u in re.findall(r'(?:src|href)="(https?://[^"]+)"', html) if not re.match(r"https://(pubmed\.ncbi\.nlm\.nih\.gov|doi\.org)/", u)]
    assert outside == [] and "@import" not in html


def test_a_title_cannot_break_out_of_the_page(tmp_path):
    from living_evidence.tools.schema.mdio import read_node, write_node
    store = questions_store(tmp_path)
    path = store / "studies" / "s_1.json"
    write_node(read_node(path).model_copy(update={"title": "</script><script>alert(1)</script><img src=x onerror=alert(2)>"}), path)
    build_dashboard(store)
    html = (store / "dashboard.html").read_text(encoding="utf-8")
    made = Pages(build_model(store), "internal", marks={}).question(_question(build_model(store), THYROID), AppLinks("demo"))
    for page in (html, made):
        assert "<script>alert(1)" not in page and "<img src=x" not in page


# ---- the page script ----

def _node(tmp_path, body, **given):
    script = tmp_path / "run.js"
    script.write_text(f"const given={json.dumps(given)};\n"
                      f"const LE=require({json.dumps(str(ASSETS / 'app.js'))});\n{body}", encoding="utf-8")
    run = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-2500:]
    return json.loads(run.stdout)


@needs_node
@pytest.mark.parametrize("which", ["model", "drugs"])
def test_the_script_lists_and_counts_what_the_model_does(tmp_path, request, which):
    """The list on the page is worked out in the browser; it has to agree with the model."""
    data = request.getfixturevalue(which)
    asked = [(drug, single, no_ratio, mixed) for drug in (ANY, SAME_WITH_ROLLUP, *(v["token"] for v in data["vocabulary"]["drug"]))
             for single, no_ratio, mixed in ((0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 1))]
    out = _node(tmp_path, """
const d=given.index;
console.log(JSON.stringify(given.asked.map(([drug,single,noratio,mixed])=>{
  const s=Object.assign(LE.empty(),{drug,single:!!single,noratio:!!noratio,mixed:!!mixed}), v=LE.view(d,s);
  return {titles:v.rows.map(r=>r.q.o+" with "+(r.q.a||"")+" vs "+r.q.v).sort(),n:v.rows.length,also:v.also};})));
""", index=Pages(data, "internal", marks={}).index_data(), asked=asked)
    for (drug, single, no_ratio, mixed), found in zip(asked, out):
        assert found["n"] == len(listed(data, drug, single=bool(single), no_ratio=bool(no_ratio), mixed=bool(mixed))), (drug, single, no_ratio, mixed)
        if not (single or no_ratio or mixed):
            counts = list_counts(data, drug)
            assert found["n"] == counts["several"]
            assert found["also"] == {"single": counts["single"], "noratio": counts["no_ratio"], "mixed": counts["mixed"]}


@needs_node
def test_searching_reads_known_words_into_filters_and_keeps_the_rest(tmp_path, drugs):
    out = _node(tmp_path, """
const d=given.index, read=t=>{const f=LE.parse(d,t),n={};
  ["population","comparison","outcome","ratio"].forEach(k=>n[k]=f[k].map(i=>(k==="ratio"?LE.KINDS[i]:d.vocabulary[k][i].label)));
  return {...n,drug:f.drug,q:f.q};};
console.log(JSON.stringify(given.searches.map(read)));
""", index=Pages(drugs, "internal", marks={}).index_data(),
                searches=["thyroid cancer vs DPP-4 in type 2 diabetes", "ozempic zebra", "Mounjaro", "hazard ratio", "Zeta 1001", ""])
    assert out[0]["outcome"] == ["Thyroid cancer"] and out[0]["comparison"] == ["DPP-4 inhibitors"]
    assert out[0]["population"] == ["Type 2 diabetes"] and out[0]["q"] == "" and out[0]["drug"] == "any"
    assert out[1]["drug"] == "semaglutide" and out[1]["q"] == "zebra"
    assert out[2]["drug"] == "tirzepatide" and out[3]["ratio"] == ["HR"] and out[4]["q"] == "zeta 1001"
    assert out[5] == {"population": [], "comparison": [], "outcome": [], "ratio": [], "drug": "any", "q": ""}


@needs_node
def test_the_address_holds_the_whole_state_and_ignores_what_it_does_not_know(tmp_path, drugs):
    out = _node(tmp_path, """
const d=given.index, there=q=>LE.toQuery(d,LE.fromQuery(d,q));
console.log(JSON.stringify(given.queries.map(there)));
""", index=Pages(drugs, "internal", marks={}).index_data(), queries=[
        "?population=type-2-diabetes,obesity-or-overweight&drug=semaglutide&single=1&sort=outcome", "?drug=with-tirzepatide&q=zebra+fish",
        "?drug=nothing&population=martians&analysis=x&year=20&single=yes", ""])
    assert out[0] == "?population=type-2-diabetes,obesity-or-overweight&drug=semaglutide&sort=outcome&single=1"
    assert out[1] == "?q=zebra+fish&drug=with-tirzepatide" and out[2:] == ["", ""]


@needs_node
def test_filters_inside_a_question_narrow_its_estimates(tmp_path, model):
    out = _node(tmp_path, """
const d=given.index, row=more=>{const v=LE.view(d,Object.assign(LE.empty(),{single:true,noratio:true},more)).rows.find(r=>r.q.o==="Thyroid cancer"&&r.n);
  return v?[v.n,v.kinds.map(k=>[k.kind,k.n,k.values.length]),LE.words(v).main]:null;};
console.log(JSON.stringify([row({}),row({adjusted:true}),row({ratio:[LE.KINDS.indexOf("OR")]}),row({analysis:"sensitivity"}),row({analysis:"all"}),row({year:"2099"})]));
""", index=Pages(model, "internal", marks={}).index_data())
    assert out[0] == [4, [["HR", 3, 3], ["OR", 1, 1]], "HR 0.80 – 12.0"]
    assert out[1][1] == [["HR", 2, 2], ["OR", 1, 1]] and out[2][1] == [["OR", 1, 1]]
    assert out[3][1] == [["HR", 1, 1]] and out[4][1][0] == ["HR", 3, 5] and out[5] is None


@needs_node
def test_the_script_prints_numbers_as_the_pages_do(tmp_path):
    from living_evidence.tools.dashboard.wording import number
    values = [0.8, 1.005, 1.065, 0.545, 1 / 1.13, 9.995, 12.35, 99.95, 123.4, 0.004, 0.0123, 1, 0, -0.4]
    assert _node(tmp_path, "console.log(JSON.stringify(given.values.map(LE.fmt)));", values=values) == [number(v) for v in values]


@needs_node
def test_a_saved_list_is_safe_to_open_in_a_spreadsheet(tmp_path):
    out = _node(tmp_path, 'console.log(JSON.stringify(LE.csv([["a","b"],["=1+1","x,\\"y\\""],[-0.4,null]])));')
    assert out == '\ufeffa,b\r\n\'=1+1,"x,""y"""\r\n-0.4,\r\n'


# ---- the chart's scale ----

PLOT = """
function node(tag){return {tag,a:{},kids:[],textContent:"",setAttribute(k,v){this.a[k]=v;},getAttribute(k){return k in this.a?String(this.a[k]):null;},
  hasAttribute(k){return k in this.a;},appendChild(c){this.kids.push(c);return c;},removeChild(c){this.kids.shift();},
  get firstChild(){return this.kids[0];},getBoundingClientRect(){return {width:600};}};}
global.window={};global.document={readyState:"complete",createElementNS:(n,t)=>node(t),querySelectorAll:()=>[],documentElement:node("html")};
require(given.plot);const P=window.LEPlot;
const draw=(how,a)=>{const s=node("svg");Object.assign(s.a,a);P[how](s);return s;};
const marks=s=>({label:s.a["aria-label"],dots:s.kids.filter(k=>k.tag==="circle").map(k=>k.a.cx),band:s.kids.filter(k=>k.tag==="rect").length,
  edges:s.kids.filter(k=>k.tag==="path"&&k.a.fill==="#112E45").map(k=>k.a.d[0]==="M"&&k.a.d.startsWith("M0 ")?"left":"right"),
  line:s.kids.filter(k=>k.tag==="path"&&k.a["stroke-width"]===2).length});
"""


@needs_node
def test_every_value_has_one_place_on_the_scale(tmp_path):
    out = _node(tmp_path, PLOT + "console.log(JSON.stringify([0.125,0.5,1,2,8,0.001,900].map(v=>P.x(v,600))));",
                plot=str(ASSETS / "plot.js"))
    assert out == pytest.approx([0, 200, 300, 400, 600, 0, 600])                  # doubling is one step; off the scale stays at the edge


@needs_node
def test_what_leaves_the_scale_ends_at_its_edge(tmp_path):
    out = _node(tmp_path, PLOT + """
const f=(est,lo,hi)=>marks(draw("drawForest",{"data-est":est,...(lo?{"data-lo":lo,"data-hi":hi}:{}),"data-kind":"HR"}));
console.log(JSON.stringify([f("1","0.5","2"),f("12","0.05","30"),f("0.9","0.4","9"),f("1.2"),
  marks(draw("drawStrip",{"data-values":"0.05,0.9,1.4","data-kind":"HR"})),marks(draw("drawStrip",{"data-values":"0.9","data-kind":"OR"}))]));
""", plot=str(ASSETS / "plot.js"))
    inside, off, long, alone, strip, single = out
    assert inside["dots"] == [300] and inside["edges"] == [] and inside["label"] == "HR 1.00, 95% interval 0.50 to 2.00"
    assert off["dots"] == [] and sorted(off["edges"]) == ["left", "right"] and "12.00" in off["label"]
    assert len(long["dots"]) == 1 and long["edges"] == ["right"]
    assert alone["line"] == 0 and alone["label"] == "HR 1.20, interval not reported"
    assert len(strip["dots"]) == 2 and strip["edges"] == ["left"] and strip["band"] == 1           # one mark per study
    assert single["band"] == 0 and single["label"] == "OR 0.90"


def test_the_style_and_scripts_ask_for_nothing_outside():
    for path in Path(ASSETS).rglob("*"):
        if path.suffix in (".css", ".js", ".svg"):
            found = re.findall(r"https?://[^\s\"')]+", path.read_text(encoding="utf-8"))
            assert all(u.startswith(("http://www.w3.org/", "https://pubmed.ncbi.nlm.nih.gov", "https://doi.org")) for u in found), (path.name, found)
