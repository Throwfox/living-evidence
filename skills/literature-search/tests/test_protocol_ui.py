import json

from lit_search import protocol as protocol_ui_protocol
from lit_search import protocol_ui
from lit_search.protocol import Protocol


def _sample_protocol() -> Protocol:
    return Protocol(
        research_objective="Does X reduce Y?",
        population="adults", intervention="GLP-1 RA", comparator="placebo", outcome="MACE",
        study_design="claims", study_year_period="2022-2026", study_type="observational cohort",
        inclusion=["Adult population", "Published in study period"],
        exclusion=["Case report"],
        scope_string="Adults on GLP-1 RA vs placebo for MACE, observational only.",
    )


def _payload(html: str) -> dict:
    start = html.index('<script id="data" type="application/json">') + len(
        '<script id="data" type="application/json">'
    )
    end = html.index("</script>", start)
    return json.loads(html[start:end])


def test_generates_html_file_with_slug_and_mode(tmp_path):
    out = protocol_ui.generate_protocol_html(tmp_path, "demo-slug", mode="standalone")

    assert out == tmp_path / "protocol-demo-slug.html"
    assert out.exists()
    html = out.read_text(encoding="utf-8")
    assert "__DATA__" not in html
    assert "<html" in html

    data = _payload(html)
    assert data["slug"] == "demo-slug"
    assert data["mode"] == "standalone"
    assert data["prefill"] is None


def test_blank_form_defaults_to_current_five_year_window(tmp_path):
    out = protocol_ui.generate_protocol_html(tmp_path, "s", mode="standalone")
    data = _payload(out.read_text(encoding="utf-8"))

    start, end = data["default_year_period"].split("-")
    assert int(end) - int(start) == 4


def test_prefill_protocol_instance_is_serialized_into_payload(tmp_path):
    p = _sample_protocol()
    out = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend", prefill=p)
    data = _payload(out.read_text(encoding="utf-8"))

    assert data["mode"] == "structured-backend"
    assert data["prefill"]["population"] == "adults"
    assert data["prefill"]["inclusion"] == ["Adult population", "Published in study period"]
    assert data["prefill"]["study_year_period"] == "2022-2026"


def test_prefill_accepts_plain_dict_too(tmp_path):
    out = protocol_ui.generate_protocol_html(tmp_path, "s", prefill={"population": "kids"})
    data = _payload(out.read_text(encoding="utf-8"))
    assert data["prefill"] == {"population": "kids"}


def test_resource_paths_are_carried_into_payload(tmp_path):
    out = protocol_ui.generate_protocol_html(tmp_path, "s", resource_paths=["pubmed", "web"])
    data = _payload(out.read_text(encoding="utf-8"))
    assert data["resource_paths"] == ["pubmed", "web"]


def test_script_breaking_sequence_in_prefill_is_escaped(tmp_path):
    p = _sample_protocol()
    p.scope_string = "malicious </script><script>alert(1)</script> text"
    out = protocol_ui.generate_protocol_html(tmp_path, "s", prefill=p)
    html = out.read_text(encoding="utf-8")

    # The injected payload must never contain a literal closing </script> - only
    # the template's own two <script> blocks should.
    assert html.count("</script>") == 2
    data = _payload(html)
    assert "alert(1)" in data["prefill"]["scope_string"]


def test_creates_output_dir_if_missing(tmp_path):
    target = tmp_path / "nested" / "dir"
    out = protocol_ui.generate_protocol_html(target, "s")
    assert out.exists()


def test_narrow_result_is_serialized_into_payload(tmp_path):
    narrow_result = {"clarifying_questions": ["What condition?"],
                     "options": {"population": [{"wording": "adults with T2D", "reasoning": "specific"}]},
                     "note": None}
    out = protocol_ui.generate_protocol_html(tmp_path, "s", narrow=narrow_result)
    data = _payload(out.read_text(encoding="utf-8"))
    assert data["narrow"] == narrow_result


def test_narrow_defaults_to_none_when_omitted(tmp_path):
    out = protocol_ui.generate_protocol_html(tmp_path, "s")
    data = _payload(out.read_text(encoding="utf-8"))
    assert data["narrow"] is None


def test_term_expansion_is_serialized_into_payload(tmp_path):
    term_expansion = {"population_terms": ["adults", "T2D"], "intervention_terms": [],
                      "outcome_terms": [], "study_type_terms": [], "note": None}
    out = protocol_ui.generate_protocol_html(tmp_path, "s", term_expansion=term_expansion)
    data = _payload(out.read_text(encoding="utf-8"))
    assert data["term_expansion"] == term_expansion


def test_term_expansion_defaults_to_none_when_omitted(tmp_path):
    out = protocol_ui.generate_protocol_html(tmp_path, "s")
    data = _payload(out.read_text(encoding="utf-8"))
    assert data["term_expansion"] is None


def test_search_shell_embeds_iframe_pointing_at_sibling_protocol_page(tmp_path):
    protocol_ui.generate_protocol_html(tmp_path, "demo-slug")
    out = protocol_ui.generate_search_shell_html(tmp_path, "demo-slug", brand="Living Evidence")

    assert out == tmp_path / "search-demo-slug.html"
    html_text = out.read_text(encoding="utf-8")
    assert "Living Evidence" in html_text
    assert '<iframe src="protocol-demo-slug.html"' in html_text
    assert "__BRAND__" not in html_text and "__SRC__" not in html_text


def test_search_shell_accepts_a_custom_iframe_src(tmp_path):
    out = protocol_ui.generate_search_shell_html(tmp_path, "s", iframe_src="../elsewhere/protocol-s.html")
    assert '<iframe src="../elsewhere/protocol-s.html"' in out.read_text(encoding="utf-8")


def test_search_shell_escapes_brand_and_src(tmp_path):
    out = protocol_ui.generate_search_shell_html(
        tmp_path, "s", brand='<script>alert(1)</script>', iframe_src='x" onerror="alert(1)'
    )
    html_text = out.read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in html_text
    assert 'onerror="alert(1)' not in html_text


def test_search_shell_creates_output_dir_if_missing(tmp_path):
    target = tmp_path / "nested" / "dir"
    out = protocol_ui.generate_search_shell_html(target, "s")
    assert out.exists()


# --- form field/section order -------------------------------------------------

def test_query_drafts_button_comes_before_inclusion_exclusion_criteria(tmp_path):
    """User-facing workflow order: PICO -> Generate Query Drafts -> THEN
    define inclusion/exclusion (query drafting no longer depends on
    criteria that don't exist yet at that point). The criteria-generation
    button itself sits at the TOP of the criteria section -- right after
    Query drafts, before the Inclusion/Exclusion lists it fills in -- not
    buried down at Scope string, so it's the first thing seen on entering
    that part of the form."""
    out = protocol_ui.generate_protocol_html(tmp_path, "s")
    html = out.read_text(encoding="utf-8")

    picos_btn = html.index('id="generatePicosBtn"')
    year_field = html.index('id="study_year_period"')
    queries_btn = html.index('id="generateQueriesBtn"')
    keyword_rows = html.index('id="keywordRows"')
    criteria_btn = html.index('id="draftCriteriaBtn"')
    criteria_editor = html.index('id="criteriaEditor"')

    assert picos_btn < year_field < queries_btn < keyword_rows < criteria_btn < criteria_editor


# --- PICO field width/shape ----------------------------------------------------

def test_study_design_and_data_source_type_are_separate_checkbox_groups(tmp_path):
    out = protocol_ui.generate_protocol_html(tmp_path, "s")
    html = out.read_text(encoding="utf-8")
    data = _payload(html)

    assert data["study_designs"] == protocol_ui_protocol.STUDY_DESIGNS
    assert data["data_source_types"] == protocol_ui_protocol.DATA_SOURCE_TYPES
    assert 'id="studyDesignOptions"' in html
    assert 'id="dataSourceTypeOptions"' in html


def test_keywords_panel_has_an_editable_row_per_query_component(tmp_path):
    """Query drafts are built from an editable keyword row per component, so a
    user can correct the AI expansion instead of accepting it wholesale."""
    out = protocol_ui.generate_protocol_html(tmp_path, "s")
    html = out.read_text(encoding="utf-8")

    data = _payload(html)
    assert data["keyword_components"] == protocol_ui_protocol.KEYWORD_COMPONENTS
    assert 'id="kw_${c}"' in html          # one row built per component
    assert 'data-kw="${c}"' in html        # edits write back to that component


def test_empty_keyword_lists_never_shadow_the_fields_they_were_seeded_from(tmp_path):
    """Regression: buildProtocol() used to export a keywords entry for every
    component, so one export from a still-blank form wrote seven empty lists --
    and currentTerms() honoured `[]` as "set to nothing", which then shadowed
    both the field text and the AI expansion on every later render, forever.
    Empty lists are dropped on the way in AND on the way out, so the state
    heals itself instead of compounding."""
    out = protocol_ui.generate_protocol_html(tmp_path, "s", prefill={
        "population": "adults with type 2 diabetes",
        "keywords": {c: [] for c in protocol_ui_protocol.KEYWORD_COMPONENTS},
    })
    html = out.read_text(encoding="utf-8")

    assert "Array.isArray(v) && v.length" in html          # seeding drops empties
    # export drops empties (and blanked components) - run the shipped function itself
    assert _run_pure(html, "exportedKeywords",
                     'exportedKeywords({population: [], outcome: ["x"], comparator: ["y"]}, c => c !== "comparator")'
                     ) == {"outcome": ["x"]}


def test_the_year_period_parse_tolerates_the_dash_the_ai_actually_writes(tmp_path):
    """Regression: draft_picos produced "2019-2024" with an EN DASH, and the
    builder split on a literal "-" -- so y2 came back undefined and the whole
    date_range clause silently vanished from every source query."""
    out = protocol_ui.generate_protocol_html(tmp_path, "s")
    html = out.read_text(encoding="utf-8")

    assert "function yearRange()" in html
    assert r"raw.match(/\d{4}/g)" in html   # any dash, or "2019 to 2024"
    assert ".value.trim() || DATA.default_year_period || '-').split('-')" not in html


def test_retyping_a_component_releases_its_keyword_override(tmp_path):
    """Otherwise a persisted keyword row keeps overriding the field the user
    just rewrote, and the query silently stops matching the form."""
    out = protocol_ui.generate_protocol_html(tmp_path, "s")
    assert "delete keywords[el.id];" in out.read_text(encoding="utf-8")


def test_a_blank_component_contributes_no_query_clause(tmp_path):
    """Keep-blank mechanism: a blank field means no filter on that component,
    and that has to beat a stale AI term expansion rather than lose to it."""
    out = protocol_ui.generate_protocol_html(tmp_path, "s")
    html = out.read_text(encoding="utf-8")

    assert "blank means no filter" in html


def test_generated_query_drafts_are_editable_per_source(tmp_path):
    out = protocol_ui.generate_protocol_html(tmp_path, "s")
    html = out.read_text(encoding="utf-8")

    assert 'id="queryEdit"' in html
    assert 'id="resetQueryBtn"' in html


def test_criteria_editor_is_grouped_by_category(tmp_path):
    out = protocol_ui.generate_protocol_html(tmp_path, "s")
    html = out.read_text(encoding="utf-8")
    data = _payload(html)

    assert data["criteria_categories"] == protocol_ui_protocol.CRITERIA_CATEGORIES
    assert 'id="criteriaEditor"' in html


def test_publication_type_filters_have_a_three_state_control_per_type(tmp_path):
    out = protocol_ui.generate_protocol_html(tmp_path, "s")
    html = out.read_text(encoding="utf-8")

    for key in ("rct", "systematic_review", "meta_analysis"):
        assert f'id="pubtype_{key}"' in html
    for choice in ("any", "include", "exclude"):
        assert f'value="{choice}"' in html


def test_publication_type_choices_survive_a_regenerate_via_prefill(tmp_path):
    """Every AI-assist click in the webapp regenerates this form from the
    posted draft, so the choices have to round-trip through prefill or they'd
    silently reset to "any" on the first Narrow/Draft click."""
    out = protocol_ui.generate_protocol_html(tmp_path, "s", prefill={
        "publication_types": {"rct": "include", "systematic_review": "exclude", "meta_analysis": "exclude"},
    })
    data = _payload(out.read_text(encoding="utf-8"))

    assert data["prefill"]["publication_types"] == {
        "rct": "include", "systematic_review": "exclude", "meta_analysis": "exclude",
    }


def test_query_builder_knows_each_source_publication_type_syntax(tmp_path):
    """PubMed/MEDLINE tag publication types with [pt], Embase with /it index
    terms; WoS and Scopus have no RCT document type at all, so those fall
    back to topic search -- same per-source-guide convention the date-range
    and baseline exclusion clauses already follow."""
    out = protocol_ui.generate_protocol_html(tmp_path, "s")
    html = out.read_text(encoding="utf-8")

    assert "randomized controlled trial[pt]" in html
    assert "meta-analysis[pt]" in html
    assert "'systematic review'/it" in html
    assert 'TS=("systematic review")' in html
    assert 'TITLE-ABS-KEY("meta-analysis")' in html


def test_pico_fields_are_full_width_textareas(tmp_path):
    out = protocol_ui.generate_protocol_html(tmp_path, "s")
    html = out.read_text(encoding="utf-8")

    for field in ("population", "intervention", "comparator", "outcome"):
        assert f'<textarea id="{field}"' in html
        assert f'<input type="text" id="{field}"' not in html


def _run_pure(html: str, name: str, call: str, deps: tuple[str, ...] = ()):
    """Evaluate `call` against the template's own <pure:NAME> block under node; JSON result.
    `deps` names other <pure:...> blocks the block calls; they are prepended, in order."""
    import re
    import shutil
    import subprocess

    import pytest

    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    src = ""
    for n in (*deps, name):
        m = re.search(rf"// <pure:{n}>(.*?)// </pure:{n}>", html, re.S)
        assert m, f"{n} must stay wrapped in <pure:{n}> markers so it can be tested"
        src += m.group(1) + "\n"
    out = subprocess.run([node, "-e", src + f"process.stdout.write(JSON.stringify({call}));"],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def _run_join_clauses(html: str, texts: list[str], not_joiner: str) -> str:
    """Execute the template's own joinClauses (the shipped JS, not a copy) under node."""
    import re
    import shutil
    import subprocess

    import pytest

    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    m = re.search(r"// <pure:joinClauses>(.*?)// </pure:joinClauses>", html, re.S)
    assert m, "joinClauses must stay wrapped in <pure:joinClauses> markers so it can be tested"
    script = m.group(1) + f"\nprocess.stdout.write(joinClauses({json.dumps(texts)}, {json.dumps(not_joiner)}));"
    return subprocess.run([node, "-e", script], capture_output=True, text=True, check=True).stdout


def test_not_clause_is_not_joined_with_and(tmp_path):
    """Regression: clauses were joined with ' AND ', giving 'A AND NOT (x)'. PubMed
    silently drops that NOT and searches 'A AND x' (318 letters instead of 5,480
    non-letters, live-checked); WoS rejects it with HTTP 400."""
    html = protocol_ui.generate_protocol_html(tmp_path, "s").read_text(encoding="utf-8")

    assert _run_join_clauses(html, ["(a)", "(b)", "NOT (letter[pt])"], " ") == "(a) AND (b) NOT (letter[pt])"
    assert _run_join_clauses(html, ["(a)", "NOT DT=(Letter)", "(c)"], " ") == "(a) NOT DT=(Letter) AND (c)"
    # Scopus's documented exclusion operator is AND NOT - its joiner keeps it.
    assert _run_join_clauses(html, ["(a)", "NOT DOCTYPE(le)"], " AND ") == "(a) AND NOT DOCTYPE(le)"
    assert _run_join_clauses(html, [], " ") == ""


def test_each_source_declares_how_a_not_clause_joins(tmp_path):
    html = protocol_ui.generate_protocol_html(tmp_path, "s").read_text(encoding="utf-8")
    import re
    joins = dict(re.findall(r"(\w+): \{ label: '[^']+',\s*notJoin: '([^']*)'", html))
    assert joins == {"pubmed": " ", "medline": " ", "embase": " ", "wos": " ", "scopus": " AND "}


# ---- real-browser checks (headless Chrome/Edge; skipped when neither is installed) ----

def _browser():
    import shutil
    from pathlib import Path as _P
    for cand in (shutil.which("chrome"), shutil.which("google-chrome"), shutil.which("chromium"),
                 r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
        if cand and _P(cand).exists():
            return cand
    return None


def _run_in_browser(page, script: str) -> dict:
    """Load a copy of the generated form with `script` appended; the script must
    leave JSON in <pre id="__out">. Returns that JSON."""
    import re
    import subprocess

    import pytest

    browser = _browser()
    if not browser:
        pytest.skip("no headless Chrome/Edge available")
    probe = page.with_name("probe-" + page.name)
    probe.write_text(page.read_text(encoding="utf-8").replace(
        "</body>", f"<script>{script}</script></body>"), encoding="utf-8")
    dom = subprocess.run([browser, "--headless=new", "--disable-gpu", "--virtual-time-budget=4000",
                          "--dump-dom", probe.as_uri()], capture_output=True, text=True,
                         encoding="utf-8", timeout=60).stdout
    # last match: --dump-dom also serializes the probe <script>, whose source contains the tag text
    found = re.findall(r'<pre id="__out">(.*?)</pre>', dom, re.S)
    assert found, "probe script produced no output"
    import html as _html
    return json.loads(_html.unescape(found[-1]))


_DUMP = "document.body.insertAdjacentHTML('beforeend', '<pre id=\"__out\">' + " \
        "JSON.stringify(%s).replace(/&/g,'&amp;').replace(/</g,'&lt;') + '</pre>');"
_SENTENCE = "adults with type 2 diabetes or obesity eligible for GLP-1 RA therapy"
_RAW_FORM = {"research_objective": "GLP-1 RA and cancer", "population": _SENTENCE,
             "intervention": "GLP-1 receptor agonist use (any agent)", "comparator": "",
             "outcome": "any cancer outcome", "study_design": [], "study_year_period": "2022-2026",
             "study_type": "", "inclusion": [], "exclusion": [], "scope_string": ""}
_EXPANSION = {"population_terms": ["type 2 diabetes", "obesity"],
              "intervention_terms": ["semaglutide", "GLP-1 receptor agonist"],
              "outcome_terms": ["cancer", "neoplasm"], "note": "AI-expanded"}


def test_ai_term_expansion_survives_the_regenerate_round_trip(tmp_path):
    """Regression (live-reproduced): "Generate Query Drafts with AI" posted
    buildProtocol(), whose `keywords` held the raw comma-split field text as if
    the user had typed it; the regenerated form then ranked those "edits" above
    the new AI expansion - so the drafts stayed whole PICO sentences as exact
    [tiab] phrases (0 PubMed hits) while the note claimed "AI-expanded"."""
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend", prefill=_RAW_FORM)
    posted = _run_in_browser(page, _DUMP % "buildProtocol()")
    assert posted["keywords"] == {}          # nothing hand-edited -> nothing frozen

    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend",
                                              prefill=posted, term_expansion=_EXPANSION)
    out = _run_in_browser(page, _DUMP % "{q: buildQuery('pubmed').generated, kw: document.getElementById('kw_population').value}")
    assert _SENTENCE not in out["q"]
    assert '"type 2 diabetes"[tiab] OR "obesity"[tiab]' in out["q"]
    assert '"semaglutide"[tiab]' in out["q"]
    assert out["kw"] == "type 2 diabetes, obesity"


def test_hand_edited_keywords_still_win_over_the_ai_expansion(tmp_path):
    page = protocol_ui.generate_protocol_html(
        tmp_path, "s", mode="structured-backend",
        prefill={**_RAW_FORM, "keywords": {"population": ["adults with T2D"]}}, term_expansion=_EXPANSION)
    out = _run_in_browser(page, _DUMP % "{q: buildQuery('pubmed').generated, kw: buildProtocol().keywords}")
    assert '"adults with T2D"[tiab]' in out["q"]
    assert out["kw"] == {"population": ["adults with T2D"]}


def _run_served(page, script: str) -> dict:
    """Like _run_in_browser, but over http:// - postMessage needs a real origin
    (file:// pages have origin "null"), matching how the webapp serves the form."""
    import functools
    import http.server
    import threading

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(page.parent))
    handler.log_message = lambda *a, **k: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        class _Served:  # quacks like a Path for _run_in_browser
            name = page.name
            def with_name(self, n):
                p = page.with_name(n)
                return type("_P", (), {"write_text": p.write_text, "name": n,
                                       "as_uri": lambda s: f"http://127.0.0.1:{server.server_port}/{n}"})()
            def read_text(self, **kw):
                return page.read_text(**kw)
        return _run_in_browser(_Served(), script)
    finally:
        server.shutdown()


# Collect every message the form posts (in a top-level page window.top === window,
# so postToHost lands here), run `action`, then dump.
_CAPTURE = """
const __msgs = [];
window.addEventListener('message', e => { const d = e.data || {}; __msgs.push({type: d.type,
  then_export: d.then_export, raw_drafts: d.raw_drafts,
  pubmed: d.queries_by_source ? d.queries_by_source.pubmed[0].text : undefined}); });
setTimeout(() => { %s }, 50);
setTimeout(() => { """ + (_DUMP % "__msgs") + """ }, 600);
"""


def test_export_without_ai_query_drafts_generates_them_first(tmp_path):
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend", prefill=_RAW_FORM)
    msgs = _run_served(page, _CAPTURE % "document.getElementById('exportProtocol').click();")
    types = [m["type"] for m in msgs]
    assert "literature-search:ready" in types                     # host can hand back an export
    assert "literature-search:save" not in types                  # raw drafts are not saved silently
    [ask] = [m for m in msgs if m["type"] == "literature-search:draft-queries"]
    assert ask["then_export"] is True


def test_export_with_ai_query_drafts_saves_directly(tmp_path):
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend",
                                              prefill=_RAW_FORM, term_expansion=_EXPANSION)
    msgs = _run_served(page, _CAPTURE % "document.getElementById('exportQueries').click();")
    [save] = [m for m in msgs if m["type"] == "literature-search:save"]
    assert save["raw_drafts"] == []
    assert '"semaglutide"[tiab]' in save["pubmed"]
    assert not [m for m in msgs if m["type"] == "literature-search:draft-queries"]


def test_host_requested_export_always_saves_and_reports_raw_components(tmp_path):
    # After the host ran the AI step (or it failed) it asks for the export: never
    # re-ask for AI (no loop) - save, and say which components are still raw.
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend", prefill=_RAW_FORM)
    msgs = _run_served(page, _CAPTURE % "window.postMessage({type: 'literature-search:export'}, window.location.origin);")
    [save] = [m for m in msgs if m["type"] == "literature-search:save"]
    assert save["raw_drafts"] == ["population", "intervention", "outcome"]
    assert not [m for m in msgs if m["type"] == "literature-search:draft-queries"]


def test_standalone_export_is_unchanged_download(tmp_path):
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="standalone", prefill=_RAW_FORM)
    # stub the real file download (it stalls headless Chrome) and record that it ran
    msgs = _run_served(page, _CAPTURE % ("download = (name) => __msgs.push({type: 'downloaded:' + name});"
                                         "document.getElementById('exportProtocol').click();"))
    assert [m["type"] for m in msgs] == ["downloaded:protocol-s.json"]   # no host to ask; still downloads


def test_split_terms_never_leaves_a_boolean_or_inside_a_term(tmp_path):
    html = protocol_ui.generate_protocol_html(tmp_path, "s").read_text(encoding="utf-8")
    assert _run_pure(html, "splitTerms", "splitTerms('semaglutide OR Ozempic, cancer; tumor')") == \
        ["semaglutide", "Ozempic", "cancer", "tumor"]


def test_ai_terms_with_boolean_or_are_split_before_quoting(tmp_path):
    """Expansions already baked into existing forms (from the old prompt) carry
    entries like "semaglutide OR Ozempic" - quoted whole, they matched nothing."""
    exp = {**_EXPANSION, "intervention_terms": ["semaglutide OR Ozempic OR Wegovy"]}
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend",
                                              prefill=_RAW_FORM, term_expansion=exp)
    q = _run_in_browser(page, _DUMP % "buildQuery('pubmed').generated")
    assert '("semaglutide"[tiab] OR "Ozempic"[tiab] OR "Wegovy"[tiab])' in q
    assert "OR Ozempic OR" not in q


def test_split_terms_is_bracket_and_quote_aware(tmp_path):
    html = protocol_ui.generate_protocol_html(tmp_path, "s").read_text(encoding="utf-8")
    descriptor = "Any vaccine (broad, not restricted to a specific vaccine or platform)"
    assert _run_pure(html, "splitTerms", f"splitTerms({json.dumps(descriptor)})") == [descriptor]
    assert _run_pure(html, "splitTerms", "splitTerms('a (b OR c), d')") == ["a (b OR c)", "d"]
    assert _run_pure(html, "splitTerms", "splitTerms('\"x, y\" , z')") == ['"x, y"', "z"]
    assert _run_pure(html, "splitTerms", "splitTerms('a [b; c] OR d')") == ["a [b; c]", "d"]
    assert _run_pure(html, "splitTerms", "splitTerms('semaglutide OR Ozempic, cancer; tumor')") == \
        ["semaglutide", "Ozempic", "cancer", "tumor"]
    # unbalanced brackets degrade exactly as the old plain split did
    assert _run_pure(html, "splitTerms", "splitTerms('foo (bar, baz')") == ["foo (bar", "baz"]
    assert _run_pure(html, "splitTerms", "splitTerms('foo bar), baz')") == ["foo bar)", "baz"]


_SEED_DEPS = ("splitTerms", "seedTermsFromRaw")


def test_seed_terms_from_raw_keeps_the_head_concept_and_drops_descriptors_per_term(tmp_path):
    html = protocol_ui.generate_protocol_html(tmp_path, "s").read_text(encoding="utf-8")

    def seed(text):
        return _run_pure(html, "seedTermsFromRaw", f"seedTermsFromRaw({json.dumps(text)})", ("splitTerms",))

    assert seed("Any vaccine (broad, not restricted to a specific vaccine or platform)") == ["vaccine", "vaccines"]
    assert seed("Any outcome (effectiveness, safety, mortality, or methodological/bias-reduction outcomes)") == []
    assert seed("semaglutide, dose not restricted") == ["semaglutide"]
    assert seed("semaglutide, liraglutide, any agent") == ["semaglutide", "liraglutide"]
    assert seed("all-cause mortality, any cancer") == ["all-cause mortality", "cancer", "cancers"]
    assert seed("effects regardless of age group") == []
    assert seed("semaglutide, liraglutide (Victoza)") == ["semaglutide", "liraglutide (Victoza)"]
    assert seed("any vaccines, Any vaccine") == ["vaccines", "vaccine"]   # de-duplicated, order kept
    # a multi-word concept keeps its whole phrase; "Any" and the descriptor never reach the query
    assert seed("Any COVID-19 vaccine (mRNA or inactivated)") == ["COVID-19 vaccine"]
    assert seed("any cancer incidence in adults") == ["cancer incidence in adults"]
    assert seed("Any vaccine not restricted to a platform") == []
    assert seed("") == []


def test_is_non_restrictive_means_the_text_contributes_no_terms(tmp_path):
    html = protocol_ui.generate_protocol_html(tmp_path, "s").read_text(encoding="utf-8")

    def check(text):
        return _run_pure(html, "isNonRestrictive", f"isNonRestrictive({json.dumps(text)})", _SEED_DEPS)

    for text in ("Any outcome (effectiveness, safety, mortality, or methodological/bias-reduction outcomes)",
                 "any agent", "Any treatment", "patients regardless of age", "unrestricted"):
        assert check(text) is True, text
    for text in ("Any vaccine (broad, not restricted to a specific vaccine or platform)", "Any cancer",
                 "all-cause mortality", "all cause mortality", "Anyone aged 65+",
                 "any cancer incidence in adults", "semaglutide", "target trial emulation", ""):
        assert check(text) is False, text


# The real tte-vaccine protocol values.
_VACCINE_FORM = {**_RAW_FORM,
                 "population": "", "comparator": "", "study_type": "",
                 "intervention": "Any vaccine (broad, not restricted to a specific vaccine or platform)",
                 "outcome": "Any outcome (effectiveness, safety, mortality, or methodological/bias-reduction outcomes)",
                 "study_design": ["target trial emulation", "new-user active-comparator cohort"],
                 "study_year_period": "2022-2026"}


def test_any_x_descriptor_keeps_its_head_concept_in_the_real_page(tmp_path):
    """Regression (live-reproduced, tte-vaccine): the descriptor split at its inner
    comma into "Any vaccine (broad"[tiab] OR "not restricted ...)"[tiab] -> 0 hits.
    Dropping the whole field was too blunt: "Any vaccine" still restricts to vaccines."""
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend", prefill=_VACCINE_FORM)
    out = _run_in_browser(page, _DUMP % "{q: buildQuery('pubmed').generated, raw: rawDraftComponents(),"
                                        " iv: currentTerms('intervention'), oc: currentTerms('outcome'),"
                                        " ph: document.getElementById('kw_outcome').placeholder,"
                                        " note: document.getElementById('notEncoded').textContent}")
    q = out["q"]
    assert '("vaccine"[tiab] OR "vaccines"[tiab])' in q
    assert '"Any vaccine (broad"' not in q
    assert "not restricted" not in q
    assert "outcome" not in q.lower()
    import re
    assert not [p for p in re.findall(r'"([^"]*)"\[tiab\]', q) if p.count("(") != p.count(")")]
    assert '("target trial emulation"[tiab] OR "new-user active-comparator cohort"[tiab])' in q
    assert '"2022"[dp] : "2026"[dp]' in q
    assert "NOT (letter[pt]" in q
    assert out["iv"] == ["vaccine", "vaccines"] and out["oc"] == []
    assert "intervention" in out["raw"] and "outcome" not in out["raw"]
    assert out["ph"] == "(any — no filter on this component)"
    assert "Outcome" in out["note"] and "(blank or not restrictive)" in out["note"]


def test_ai_terms_win_over_the_seeded_head_concept(tmp_path):
    exp = {"intervention_terms": ["vaccine", "vaccination", "immunization"], "note": "AI-expanded"}
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend",
                                              prefill=_VACCINE_FORM, term_expansion=exp)
    q = _run_in_browser(page, _DUMP % "buildQuery('pubmed').generated")
    assert '"vaccine"[tiab] OR "vaccination"[tiab] OR "immunization"[tiab]' in q
    assert '"vaccines"[tiab]' not in q


def test_descriptor_free_field_is_split_as_before(tmp_path):
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend",
                                              prefill={**_RAW_FORM,
                                                       "intervention": "semaglutide, liraglutide (Victoza)"})
    out = _run_in_browser(page, _DUMP % "{iv: currentTerms('intervention'), raw: rawDraftComponents()}")
    assert out["iv"] == ["semaglutide", "liraglutide (Victoza)"]
    assert "intervention" in out["raw"]


# ---- changed research question / PICO prompt -------------------------------------

def test_scope_baseline_is_baked_into_the_page_data(tmp_path):
    out = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend",
                                             scope_baseline=["q", "adults", "", "", "", ""])
    assert _payload(out.read_text(encoding="utf-8"))["scope_baseline"] == ["q", "adults", "", "", "", ""]
    out = protocol_ui.generate_protocol_html(tmp_path, "s")
    assert _payload(out.read_text(encoding="utf-8"))["scope_baseline"] is None


def test_scope_changed_compares_trimmed_fields(tmp_path):
    html = protocol_ui.generate_protocol_html(tmp_path, "s").read_text(encoding="utf-8")
    assert _run_pure(html, "scopeChanged", "scopeChanged(['a', 'b'], [' a ', 'b'])") is False
    assert _run_pure(html, "scopeChanged", "scopeChanged(['a', 'b'], ['a', 'c'])") is True
    assert _run_pure(html, "scopeChanged", "scopeChanged(null, ['a'])") is False


_WITH_CRITERIA = {**_RAW_FORM, "inclusion": ["cancer outcome reported"], "scope_string": "adults; cancer"}
_EDIT_OUTCOME = ("const o = document.getElementById('outcome'); o.value = 'heart failure';"
                 "o.dispatchEvent(new Event('input'));")


def test_editing_pico_after_criteria_exist_shows_the_prompt_and_keep_dismisses_it(tmp_path):
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend",
                                              prefill=_WITH_CRITERIA)
    out = _run_in_browser(page, "const before = document.getElementById('scopeChanged').hidden;"
                          + _EDIT_OUTCOME
                          + "const shown = !document.getElementById('scopeChanged').hidden;"
                          + "document.getElementById('scopeKeep').click();"
                          + _DUMP % "{before, shown, after: document.getElementById('scopeChanged').hidden}")
    assert out == {"before": True, "shown": True, "after": True}


def test_no_prompt_when_there_are_no_dependent_drafts_yet(tmp_path):
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend", prefill=_RAW_FORM)
    out = _run_in_browser(page, _EDIT_OUTCOME + _DUMP % "document.getElementById('scopeChanged').hidden")
    assert out is True


def test_host_baseline_keeps_the_prompt_up_after_a_round_trip(tmp_path):
    # e.g. "Generate PICO" replaced the outcome but left the old criteria in place
    stale = ["GLP-1 RA and cancer", _SENTENCE, "GLP-1 receptor agonist use (any agent)", "",
             "something else", ""]
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend",
                                              prefill=_WITH_CRITERIA, scope_baseline=stale)
    out = _run_in_browser(page, _DUMP % "document.getElementById('scopeChanged').hidden")
    assert out is False


def test_regenerate_asks_the_host_and_every_message_carries_the_baseline(tmp_path):
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend",
                                              prefill=_WITH_CRITERIA)
    capture = _CAPTURE.replace("then_export: d.then_export,", "then_export: d.then_export, baseline: d.scope_baseline,")
    msgs = _run_served(page, capture % (_EDIT_OUTCOME + "document.getElementById('scopeRegenerate').click();"))
    [ask] = [m for m in msgs if m["type"] == "literature-search:regenerate-dependent"]
    assert ask["baseline"][4] == "any cancer outcome"          # what the criteria were drafted from


def test_structured_mode_offers_a_single_save_button(tmp_path):
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend", prefill=_RAW_FORM)
    out = _run_in_browser(page, _DUMP % "{label: document.getElementById('exportProtocol').textContent,"
                                        " queriesHidden: document.getElementById('exportQueries').hidden}")
    assert out == {"label": "Save protocol", "queriesHidden": True}


# ---- Save does not re-ask for AI query drafts once a query exists ------------------

def test_needs_ai_query_drafts_only_when_nothing_generated_a_query(tmp_path):
    html = protocol_ui.generate_protocol_html(tmp_path, "s").read_text(encoding="utf-8")
    run = lambda call: _run_pure(html, "needsAiQueryDrafts", call)
    assert run("needsAiQueryDrafts(['population'], false, {})") is True
    assert run("needsAiQueryDrafts([], false, {})") is False
    assert run("needsAiQueryDrafts(['population'], true, {})") is False          # AI terms exist
    assert run("needsAiQueryDrafts(['population'], false, {pubmed: 'q'})") is False  # a query exists
    assert run("needsAiQueryDrafts(['population'], false, {pubmed: '  '})") is True


def test_save_with_saved_queries_does_not_regenerate_them(tmp_path):
    saved = {"pubmed": "saved pubmed query", "embase": "saved embase query"}
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend",
                                              prefill={**_RAW_FORM, "query_overrides": saved})
    msgs = _run_served(page, _CAPTURE % "document.getElementById('exportProtocol').click();")
    assert not [m for m in msgs if m["type"] == "literature-search:draft-queries"]
    [save] = [m for m in msgs if m["type"] == "literature-search:save"]
    assert save["pubmed"] == "saved pubmed query"


def test_save_after_ai_drafts_does_not_ask_again_even_if_a_component_got_no_terms(tmp_path):
    partial = {"population_terms": ["type 2 diabetes"], "note": "AI-expanded"}   # no outcome terms
    page = protocol_ui.generate_protocol_html(tmp_path, "s", mode="structured-backend",
                                              prefill=_RAW_FORM, term_expansion=partial)
    msgs = _run_served(page, _CAPTURE % "document.getElementById('exportProtocol').click();")
    assert not [m for m in msgs if m["type"] == "literature-search:draft-queries"]
    [save] = [m for m in msgs if m["type"] == "literature-search:save"]
    assert "outcome" in save["raw_drafts"]          # still reported, so the host can warn
