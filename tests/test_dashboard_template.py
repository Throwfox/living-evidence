from living_evidence.tools.dashboard.build import _TEMPLATE


def test_template_has_its_tabs_and_markers_and_no_external_refs():
    html = _TEMPLATE.read_text(encoding="utf-8")
    assert "__DATA__" in html
    assert "__DATA_START__" in html and "__DATA_END__" in html
    for tab in ("Overview", "Questions", "Evidence comparisons", "Canonical Questions"):
        assert tab in html
    # The distance tab is hidden in this release.
    assert "Advanced distance" not in html
    assert "Study fidelity" not in html
    assert "tabFidelity" not in html
    assert "Eligible questions without comparison rows" in html
    assert "eligible questions currently have no comparison rows" in html
    # self-contained: no external resource loads
    assert "http://" not in html and "https://" not in html
    assert 'src="//' not in html and "@import" not in html
    # agreement vocab present so the JS can color them; no verdict on the authors' wording
    for token in ("concordant", "conflicting", "mixed"):
        assert token in html
    for token in ("overclaim", "unsupported", "caveat_omitted"):
        assert token not in html
    assert "--bg:#F7F7F4" in html
    assert "--accent:#147D70" in html
    assert "system-ui" in html
    assert "#0f1115" not in html
