"""The dashboard's analysis filter, its plain controls and the guide to reading it."""
import json
import re
import shutil

import pytest

from living_evidence.tools.dashboard.build import _TEMPLATE, build_dashboard
from tests.test_dashboard_synthesis import _page_harness, _real_store
from tests.test_synthesis_run import _Store

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

OPEN = """
byId.nav.children[1].onclick();
const heads=()=>walk(byId.main,[]).filter(n=>n.tag==="h4").map(n=>n.textContent);
const choose=(name,v)=>{const c=walk(byId.main,[]).find(n=>n.tag==="select"&&n.name===name);c.value=v;c.onchange();};
"""


@pytest.fixture
def html(tmp_path):
    from living_evidence.tools.synthesis.profile import load_profile
    from living_evidence.tools.synthesis.synthesize import run_synthesis
    from tests.test_synthesis_run import VOCAB
    s = _Store(tmp_path / "store")
    for study in ("s_1", "s_2"):
        s.study(study)
    s.finding("c_main", "s_1", value=0.80, ci=(0.6, 0.95), label={"analysis_type": "main"})
    s.finding("c_sens", "s_1", value=0.70, ci=(0.5, 0.9), label={"analysis_type": "sensitivity"})
    s.finding("c_women", "s_1", value=0.60, ci=(0.4, 0.9), label={
        "analysis_type": "subgroup", "adjustment": "partly_adjusted"})
    s.finding("c_two", "s_2", value=1.20, ci=(0.9, 1.6), label={"analysis_type": "unclear"})
    run_synthesis(s.root, load_profile(), VOCAB)
    path = s.root / "claims" / "c_women.json"        # named afterwards, so its class stays current
    claim = json.loads(path.read_text())
    claim["estimate_attributes"] = {**(claim["estimate_attributes"] or {}), "analysis_id": "Women <only>", "analysis_population": "Women aged 65+"}
    path.write_text(json.dumps(claim))
    build_dashboard(s.root)
    return (s.root / "dashboard.html").read_text(encoding="utf-8")


def test_one_estimate_per_study_is_the_default_and_the_counts_say_so(tmp_path, html):
    out = _page_harness(tmp_path, html, OPEN + "console.log(JSON.stringify({h:heads(),t:text(byId.main)}));")
    assert out["h"][0] == "Hazard ratios: 2 estimates from 2 studies, one per study"
    assert "HR 0.70" not in out["t"] and "Women <only>" not in out["t"]


def test_the_analysis_filter_shows_every_estimate_of_a_kind(tmp_path, html):
    out = _page_harness(tmp_path, html, OPEN + """
const seen={};
for(const v of ["main","sensitivity","subgroup","unclear","all"]){choose("analysis",v);
  seen[v]={h:heads(),t:text(byId.main)};}
console.log(JSON.stringify(seen));""")
    assert out["main"]["h"][0] == "Hazard ratios: 1 estimate from 1 study, main analyses"
    assert out["all"]["h"][0] == "Hazard ratios: 4 estimates from 2 studies, all analyses"
    assert "HR 0.70" in out["sensitivity"]["t"] and "HR 0.80" not in out["sensitivity"]["t"]
    group = out["subgroup"]["t"]
    assert "HR 0.60" in group and "Women <only>" in group and "Women aged 65+" in group
    assert "subgroup" in group and "partly adjusted" in group
    assert "primary pick" in out["all"]["t"] and "HR 1.20" in out["unclear"]["t"]
    assert "no subgroup analyses with a ratio" in group            # why the other study is not in it


def test_the_page_header_says_what_it_counts(tmp_path, html):
    out = _page_harness(tmp_path, html, 'console.log(JSON.stringify(byId.hsub.textContent));')
    assert "4 findings in use" in out and "1 question" in out and "from 2 or more studies" in out


def test_controls_are_in_plain_words_each_with_an_explanation(tmp_path, html):
    out = _page_harness(tmp_path, html, OPEN + """
const infos=walk(byId.main,[]).filter(n=>n.className==="tip").map(text);
const controls=walk(byId.main,[]).filter(n=>(n.className||"").startsWith("control")&&n.tag==="label");
console.log(JSON.stringify({t:text(byId.main),infos,controls:controls.length,
  each:controls.every(c=>walk(c,[]).some(n=>n.className==="info"))}));""")
    for words in ("Each comparator separately", "All comparators combined", "Drug classes", "Individual drugs",
                  "Outcome groups (e.g., liver cancer)", "Specific outcomes (e.g., hepatocellular carcinoma)",
                  "Show secondary estimates and set-aside findings", "Primary pick (one per study)"):
        assert words in out["t"], words
    assert out["controls"] >= 8 and out["each"] and all(out["infos"])
    assert any("non-use and active comparators, which answer different questions" in i for i in out["infos"])
    assert "bins" not in out["t"]


def test_the_list_says_which_questions_it_holds(tmp_path, html):
    out = _page_harness(tmp_path, html, OPEN + """
choose("analysis","all");const all=text(byId.main);choose("analysis","subgroup");
console.log(JSON.stringify([all,text(byId.main)]));""")
    assert "Only questions with a ratio are listed" in out[0]
    assert "Only questions with a ratio from subgroup analyses are listed" in out[1]


@pytest.mark.parametrize("tab", [0, 1])
def test_how_to_read_this_is_on_both_tabs(tmp_path, html, tab):
    out = _page_harness(tmp_path, html, f"byId.nav.children[{tab}].onclick();" + """
const box=walk(byId.main,[]).find(n=>n.tag==="details");
console.log(JSON.stringify({t:text(box),items:walk(box,[]).filter(n=>n.tag==="ol").map(n=>n.children.length)}));""")
    t = out["t"]
    assert "How to read this" in t and "GLP-1 RA" in t and "below 1 favours GLP-1 RA" in t
    assert "never compared" in t and "Nothing is pooled" in t and out["items"] == [7]
    assert "new cancer" in t and "after diagnosis: cancer death" in t
    assert t.index("main analysis over") < t.index("whole population over") < t.index("first in the paper")


def test_every_filter_sits_in_the_same_grid():
    css = re.search(r"\.controls\{[^}]*\}", _TEMPLATE.read_text(encoding="utf-8")).group(0)
    assert "grid" in css and "minmax(" in css


def test_a_store_without_analysis_types_still_opens(tmp_path):
    store = _real_store(tmp_path)
    path = store / "synthesis" / "synthesis.json"
    data = json.loads(path.read_text())
    for estimate in data["estimates"].values():
        estimate.pop("analysis", None)
    path.write_text(json.dumps(data))
    build_dashboard(store)
    out = _page_harness(tmp_path, (store / "dashboard.html").read_text(), OPEN + """
choose("analysis","unclear");console.log(JSON.stringify(heads()));""")
    assert out[0].startswith("Hazard ratios:")


def test_the_primary_pick_is_per_comparison_when_comparators_are_combined(tmp_path, html):
    out = _page_harness(tmp_path, html, OPEN + """
const before=text(byId.main);choose("comparator","*");
console.log(JSON.stringify([before,text(byId.main)]));""")
    assert "Primary pick (one per study)" in out[0]
    assert "Primary pick (one per study and comparison)" in out[1] and "Primary pick (one per study)" not in out[1]


def test_an_unadjusted_pick_says_so(tmp_path):
    from living_evidence.tools.synthesis.profile import load_profile
    from living_evidence.tools.synthesis.synthesize import run_synthesis
    from tests.test_synthesis_run import VOCAB
    s = _Store(tmp_path / "store")
    s.study("s_1")
    s.finding("c_crude", "s_1", effect="uOR", label={})
    run_synthesis(s.root, load_profile(), VOCAB)
    build_dashboard(s.root)
    out = _page_harness(tmp_path, (s.root / "dashboard.html").read_text(encoding="utf-8"), OPEN + """
console.log(JSON.stringify(walk(byId.main,[]).filter(n=>n.className==="pill").map(n=>n.textContent)));""")
    assert out == ["unadjusted"]
