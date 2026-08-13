import json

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
    criteria_btn = html.index('id="draftCriteriaBtn"')
    inclusion_section = html.index('data-add="inclusion"')
    exclusion_section = html.index('data-add="exclusion"')

    assert picos_btn < year_field < queries_btn < criteria_btn < inclusion_section < exclusion_section


# --- PICO field width/shape ----------------------------------------------------

def test_pico_fields_are_full_width_textareas(tmp_path):
    out = protocol_ui.generate_protocol_html(tmp_path, "s")
    html = out.read_text(encoding="utf-8")

    for field in ("population", "intervention", "comparator", "outcome"):
        assert f'<textarea id="{field}"' in html
        assert f'<input type="text" id="{field}"' not in html
