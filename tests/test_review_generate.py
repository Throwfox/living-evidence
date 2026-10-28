import json
from pathlib import Path
from living_evidence.tools.review.generate import (
    ensure_review_html_current,
    generate_review_html,
)


def _seed_store(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir(); (tmp_path / "fulltext").mkdir()
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import Study, Claim, Facet, Finding, VenueType
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
              identifiers={"pmid": "42164611", "doi": "10.1/x", "pmcid": "13184147"},
              title="Barrett study", study_class="observational")
    write_node(s, tmp_path / "studies" / "s_1.json")
    c = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
              intervention=Facet(label="Liraglutide", quote="liraglutide users"),
              outcome=Facet(label="Esophageal cancer", quote="incident EC"),
              population=Facet(label="adults"), comparator=Facet(label="sleeve gastrectomy"),
              finding=Finding(effect="RR", value=1.0, ci=[0.42, 2.4], quote="RR 1.0"),
              content_key="ck_xyz")
    write_node(c, tmp_path / "claims" / "c_1.json")
    (tmp_path / "fulltext" / "s_1.xml").write_bytes(
        b'<pmc-articleset><article><front><article-meta>'
        b'<article-id pub-id-type="pmid">42164611</article-id>'
        b'<article-id pub-id-type="doi">10.1/x</article-id>'
        b'<article-title>Barrett study</article-title>'
        b'<abstract><p>incident EC RR 1.0 observed.</p></abstract></article-meta></front>'
        b'<body><sec><p>Results.</p></sec></body></article></pmc-articleset>')


def test_generate_writes_html_with_embedded_data(tmp_path):
    _seed_store(tmp_path)
    out = generate_review_html(tmp_path, slug="glp1-cancer")
    assert out.name == "review-glp1-cancer.html" and out.exists()
    html = out.read_text(encoding="utf-8")
    assert "__DATA__" not in html
    start = html.index('<script id="data"')
    payload = html[html.index('>', start) + 1: html.index('</script>', start)]
    data = json.loads(payload)
    assert data["slug"] == "glp1-cancer"
    st = data["studies"][0]
    assert st["content_key"] == "pmid:42164611"
    assert any(l["url"].endswith("42164611/") for l in st["links"])
    assert any("PMC13184147" in l["url"] for l in st["links"])
    cl = st["claims"][0]
    assert cl["content_key"] == "ck_xyz" and cl["finding"]["value"] == 1.0
    assert cl["review_key"] == (
        cl["hierarchy"]["review_keys"].get("estimate") or cl["content_key"])
    assert "incident EC" in st["fulltext"]


def test_human_only_review_page_excludes_pipeline_remediation(tmp_path):
    _seed_store(tmp_path)
    from living_evidence.tools.schema.mdio import read_node, write_node
    from living_evidence.tools.schema.models import (
        ClaimContentAssessment, ClaimRelevance, Verification,
    )

    original_path = tmp_path / "claims" / "c_1.json"
    original = read_node(original_path).model_copy(update={
        "needs_review": True,
        "review_reasons": ["verify: source conflict"],
        "extraction_check": Verification(status="mismatch", cause="source_conflict"),
        "relevance": ClaimRelevance(
            disposition="protocol_specific", reason="in scope", method="test"),
        "content_assessment": ClaimContentAssessment(
            evidence_type="quantitative", disposition="complete"),
    })
    write_node(original, original_path)
    remediation = original.model_copy(update={
        "claim_id": "c_2",
        "content_key": "ck_2",
        "review_reasons": ["verify: source not found"],
        "extraction_check": Verification(status="unsupported", cause="source_not_found"),
    })
    write_node(remediation, tmp_path / "claims" / "c_2.json")

    out = generate_review_html(tmp_path, slug="glp1-cancer", human_only=True)
    html = out.read_text(encoding="utf-8")
    start = html.index('<script id="data"')
    payload = html[html.index('>', start) + 1: html.index('</script>', start)]
    claims = json.loads(payload)["studies"][0]["claims"]
    assert [claim["claim_id"] for claim in claims] == ["c_1"]
    assert claims[0]["needs_review"] is True
    assert claims[0]["review_workload"]["disposition"] == "human_required"


def test_human_review_page_reads_raw_candidate_layer_after_curation(tmp_path):
    _seed_store(tmp_path)
    from living_evidence.tools.claims.curation import build_claim_curation
    from living_evidence.tools.schema.mdio import read_node, write_node
    from living_evidence.tools.schema.models import (
        ClaimContentAssessment, ClaimRelevance, Verification,
    )

    claim_path = tmp_path / "claims" / "c_1.json"
    claim = read_node(claim_path).model_copy(update={
        "needs_review": True,
        "review_reasons": ["verify: source conflict"],
        "extraction_check": Verification(status="mismatch", cause="source_conflict"),
        "relevance": ClaimRelevance(
            disposition="protocol_specific", reason="in scope", method="test"),
        "content_assessment": ClaimContentAssessment(
            evidence_type="quantitative", disposition="complete"),
    })
    write_node(claim, claim_path)
    result = build_claim_curation(tmp_path, apply=True)
    assert result["counts"]["curated_claims"] == 0

    out = generate_review_html(tmp_path, slug="glp1-cancer", human_only=True)
    html = out.read_text(encoding="utf-8")
    start = html.index('<script id="data"')
    payload = html[html.index('>', start) + 1: html.index('</script>', start)]
    rows = json.loads(payload)["studies"][0]["claims"]
    assert [row["claim_id"] for row in rows] == ["c_1"]


def test_existing_human_review_workspace_refreshes_when_queue_changes(tmp_path):
    _seed_store(tmp_path)
    from living_evidence.tools.schema.mdio import read_node, write_node
    from living_evidence.tools.schema.models import (
        ClaimContentAssessment, ClaimRelevance, Verification,
    )

    claim_path = tmp_path / "claims" / "c_1.json"
    claim = read_node(claim_path).model_copy(update={
        "needs_review": True,
        "review_reasons": ["verify: source conflict"],
        "extraction_check": Verification(status="mismatch", cause="source_conflict"),
        "relevance": ClaimRelevance(
            disposition="protocol_specific", reason="in scope", method="test"),
        "content_assessment": ClaimContentAssessment(
            evidence_type="quantitative", disposition="complete"),
    })
    write_node(claim, claim_path)
    out = generate_review_html(tmp_path, slug="glp1-cancer", human_only=True)
    assert '"claim_id": "c_1"' in out.read_text(encoding="utf-8")

    remediation = claim.model_copy(update={
        "review_reasons": ["verify: source not found"],
        "extraction_check": Verification(status="unsupported", cause="source_not_found"),
    })
    write_node(remediation, claim_path)

    refreshed = ensure_review_html_current(
        tmp_path, slug="glp1-cancer", human_only=True)
    html = refreshed.read_text(encoding="utf-8")
    start = html.index('<script id="data"')
    payload = html[html.index('>', start) + 1: html.index('</script>', start)]
    assert json.loads(payload)["studies"] == []
    metadata = json.loads(
        (tmp_path / "review-glp1-cancer.html.meta.json").read_text(encoding="utf-8"))
    assert metadata["claims"] == 0
    assert metadata["studies"] == 0


def test_source_panel_uses_txt_fulltext_not_abstract(tmp_path):
    """A full-text extraction backed by a dropped .txt (non-PMC) must show that
    full text in the source panel — not fall back to the abstract (study.body).
    Otherwise claims whose quotes live in the full text can never be verified or
    highlighted by the reviewer."""
    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir(); (tmp_path / "fulltext").mkdir()
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import Study, Claim, Facet, VenueType
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
              identifiers={"pmid": "111"}, title="HE study", study_class="observational",
              body="ABSTRACT ONLY — no subgroup sentence here.")
    write_node(s, tmp_path / "studies" / "s_1.json")
    c = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
              intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="HE in MELD>=15"),
              population=Facet(label="cirrhosis"), content_key="ck_1")
    write_node(c, tmp_path / "claims" / "c_1.json")
    # full text dropped as .txt (PDF->text), NOT .xml
    (tmp_path / "fulltext" / "s_1.txt").write_text(
        "Discussion: patients with HF, BMI < 30, and MELD >= 15 had greater protection.",
        encoding="utf-8")

    out = generate_review_html(tmp_path, slug="glp1-cancer")
    html = out.read_text(encoding="utf-8")
    start = html.index('<script id="data"')
    payload = html[html.index('>', start) + 1: html.index('</script>', start)]
    st = json.loads(payload)["studies"][0]
    assert "greater protection" in st["fulltext"]      # full text shown
    assert "ABSTRACT ONLY" not in st["fulltext"]        # not the abstract fallback


def test_source_panel_does_not_fall_back_to_wrong_legacy_xml(tmp_path):
    _seed_store(tmp_path)
    wrong = (b'<article><front><article-meta>'
             b'<article-id pub-id-type="pmid">99999999</article-id>'
             b'<article-title>Wrong article</article-title>'
             b'</article-meta></front><body><p>WRONG SOURCE BODY</p></body></article>')
    (tmp_path / "fulltext" / "s_1.xml").write_bytes(wrong)
    out = generate_review_html(tmp_path, slug="glp1-cancer")
    html = out.read_text(encoding="utf-8")
    start = html.index('<script id="data"')
    payload = html[html.index('>', start) + 1: html.index('</script>', start)]
    study = json.loads(payload)["studies"][0]
    assert "WRONG SOURCE BODY" not in study["fulltext"]
    assert study["fulltext_status"] == "invalid_or_unavailable"
    assert "failed identity or integrity validation" in study["fulltext"]


def test_invalid_saved_fulltext_never_masquerades_as_abstract_evidence(tmp_path):
    _seed_store(tmp_path)
    from living_evidence.tools.schema.mdio import read_node, write_node

    study_path = tmp_path / "studies" / "s_1.json"
    study = read_node(study_path).model_copy(update={
        "body": "ABSTRACT MUST NOT BE SHOWN AS FULL-TEXT EVIDENCE",
    })
    write_node(study, study_path)
    (tmp_path / "fulltext" / "s_1.xml").write_bytes(b"<broken")

    out = generate_review_html(tmp_path, slug="glp1-cancer")
    html = out.read_text(encoding="utf-8")
    start = html.index('<script id="data"')
    payload = html[html.index('>', start) + 1: html.index('</script>', start)]
    rendered = json.loads(payload)["studies"][0]

    assert rendered["fulltext_status"] == "invalid_or_unavailable"
    assert "ABSTRACT MUST NOT" not in rendered["fulltext"]
    assert "Re-run Extract" in rendered["fulltext"]


def test_template_is_static_committed_file():
    tpl = Path("src/living_evidence/tools/review/template.html").read_text(encoding="utf-8")
    assert "__DATA__" in tpl and '<script id="data"' in tpl and "buildExport" in tpl
    assert "--bg:#F7F7F4" in tpl
    assert "--accent:#147D70" in tpl
    assert 'name="viewport"' in tpl
    assert "#0f172a" not in tpl
    assert tpl.rstrip().endswith("</script></body></html>")
    assert tpl.rstrip().count("document.querySelectorAll('.cr')") == 1


def test_claimless_studies_excluded(tmp_path):
    import json as _json
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import Study, VenueType
    _seed_store(tmp_path)  # one study WITH a claim
    # add a second study with NO claims
    write_node(Study(study_id="s_2", venue_type=VenueType.peer_reviewed_journal,
                     identifiers={"pmid": "99999999"}, title="No-claims study", study_type="primary"),
               tmp_path / "studies" / "s_2.json")
    out = generate_review_html(tmp_path, slug="glp1-cancer")
    h = out.read_text(encoding="utf-8")
    s = h.index('<script id="data"'); payload = h[h.index('>', s)+1: h.index('</script>', s)]
    data = _json.loads(payload.replace('<\\/', '</'))
    keys = {x["content_key"] for x in data["studies"]}
    assert "pmid:42164611" in keys          # study with a claim kept
    assert "pmid:99999999" not in keys      # claimless study excluded


def test_template_has_study_navigator():
    from pathlib import Path
    tpl = Path("src/living_evidence/tools/review/template.html").read_text(encoding="utf-8")
    assert "studysel" in tpl and "Prev" in tpl and "Next" in tpl


def test_payload_carries_study_class_and_design(tmp_path):
    """Payload emits study_class / study_design alongside derived study_type."""
    import json as _json
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import Study, Claim, Facet, Finding, VenueType

    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir(); (tmp_path / "fulltext").mkdir()
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
              identifiers={"pmid": "11111111"},
              title="Cohort study", study_class="observational", study_design="cohort")
    write_node(s, tmp_path / "studies" / "s_1.json")
    c = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
              intervention=Facet(label="Drug A", quote="drug A users"),
              outcome=Facet(label="Outcome B", quote="outcome B"),
              population=Facet(label="adults"), comparator=Facet(label="placebo"),
              finding=Finding(effect="RR", value=0.8, ci=[0.5, 1.2], quote="RR 0.8"),
              content_key="ck_abc")
    write_node(c, tmp_path / "claims" / "c_1.json")

    out = generate_review_html(tmp_path, slug="test-cohort")
    html = out.read_text(encoding="utf-8")
    start = html.index('<script id="data"')
    raw = html[html.index('>', start) + 1: html.index('</script>', start)]
    data = _json.loads(raw.replace('<\\/', '</'))
    st = data["studies"][0]
    assert st["study_class"] == "observational"
    assert st["study_design"] == "cohort"
    assert st["study_type"] == "primary"  # derived: observational + cohort → primary
