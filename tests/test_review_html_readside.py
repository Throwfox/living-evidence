"""Task 6: read-side smoke tests — esc(), code chips, study_id, global locator.

Checks:
- claim block has id="claim-<claim_id>"
- study header renders study_id
- grounded code chip (crosswalk has ≥1 non-null id) → BioPortal link
- validated-no-crosswalk → ✓validated badge
- provisional → ⚠provisional badge
- uncoded facet → (uncoded) text
- unknown ontology system → plain system:id text, no fabricated link
- global locator script uses claim_id anchor (searches across all studies)
- XSS: labels with <script> content pass through esc()
"""
import json
from pathlib import Path

from living_evidence.tools.review.generate import generate_review_html
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, VenueType


def _seed(tmp_path: Path) -> Path:
    (tmp_path / "claims").mkdir()
    (tmp_path / "studies").mkdir()
    vroot = tmp_path / "vocab"
    vroot.mkdir()
    # MACE: validated + crosswalk (grounded)
    # prov-x: provisional, no crosswalk
    # validated-nc: validated, no crosswalk
    # CUSTOM_SYS: crosswalk with unknown system
    (vroot / "outcomes.json").write_text(
        json.dumps([
            {"code": "MACE", "label": "MACE", "status": "validated",
             "crosswalk": {"SNOMEDCT": "711434002"}},
            {"code": "prov-x", "label": "Prov X", "status": "provisional",
             "crosswalk": {}},
            {"code": "validated-nc", "label": "Val NC", "status": "validated",
             "crosswalk": {}},
            {"code": "CUSTOM_SYS", "label": "Custom", "status": "validated",
             "crosswalk": {"UNKNOWNSYS": "xyz-999"}},
        ]),
        encoding="utf-8",
    )
    for d in ("populations", "interventions", "comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")

    write_node(
        Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
              study_type="primary", title="Study One", body="some text"),
        tmp_path / "studies" / "s_1.json",
    )
    # Claim with grounded outcome (MACE has SNOMEDCT crosswalk)
    write_node(
        Claim(
            claim_id="c_abc",
            study_id="s_1",
            frame="PICO",
            intervention=Facet(label="GLP-1 RA"),
            outcome=Facet(label="MACE", code="MACE"),
            population=Facet(label="T2D"),
            content_key="ck_1",
        ),
        tmp_path / "claims" / "c_abc.json",
    )
    # Claim with provisional outcome
    write_node(
        Claim(
            claim_id="c_def",
            study_id="s_1",
            frame="PICO",
            intervention=Facet(label="Semaglutide"),
            outcome=Facet(label="Prov X", code="prov-x"),
            population=Facet(label="T2D"),
            content_key="ck_2",
        ),
        tmp_path / "claims" / "c_def.json",
    )
    # Claim with validated-no-crosswalk outcome
    write_node(
        Claim(
            claim_id="c_ghi",
            study_id="s_1",
            frame="PICO",
            intervention=Facet(label="Liraglutide"),
            outcome=Facet(label="Val NC", code="validated-nc"),
            population=Facet(label="Obese"),
            content_key="ck_3",
        ),
        tmp_path / "claims" / "c_ghi.json",
    )
    # Claim with unknown ontology system in crosswalk
    write_node(
        Claim(
            claim_id="c_jkl",
            study_id="s_1",
            frame="PICO",
            intervention=Facet(label="Tirzepatide"),
            outcome=Facet(label="Custom", code="CUSTOM_SYS"),
            population=Facet(label="T2D"),
            content_key="ck_4",
        ),
        tmp_path / "claims" / "c_jkl.json",
    )
    # Claim with no outcome code (uncoded)
    write_node(
        Claim(
            claim_id="c_mno",
            study_id="s_1",
            frame="PICO",
            intervention=Facet(label="GLP-1 RA"),
            outcome=Facet(label="Weight"),  # no code
            population=Facet(label="T2D"),
            content_key="ck_5",
        ),
        tmp_path / "claims" / "c_mno.json",
    )
    # XSS test claim
    write_node(
        Claim(
            claim_id="c_xss",
            study_id="s_1",
            frame="PICO",
            intervention=Facet(label="<script>alert(1)</script>"),
            outcome=Facet(label="outcome"),
            population=Facet(label="pop"),
            content_key="ck_xss",
        ),
        tmp_path / "claims" / "c_xss.json",
    )
    return vroot


def _html(tmp_path: Path) -> str:
    vroot = _seed(tmp_path)
    out = generate_review_html(tmp_path, "demo", vocab_root=vroot)
    return out.read_text(encoding="utf-8")


# ──────────────────────────────────────────────────────────
# Claim anchor IDs use claim_id
# ──────────────────────────────────────────────────────────

def test_claim_block_has_claim_id_anchor(tmp_path):
    """The JS must set cl.id using claim_id (not content_key).

    The review UI is client-side rendered; claim blocks are not in the static
    HTML.  We verify the template's JS source uses 'claim_id' to set the id
    attribute, and that the locator looks up 'claim-'+<claim_id>.
    """
    html = _html(tmp_path)
    # JS must set cl.id from claim_id
    assert "cl.id='claim-'+c.claim_id" in html or 'cl.id="claim-"+c.claim_id' in html or "cl.id = 'claim-'+c.claim_id" in html
    # Locator JS must reference claim_id anchor
    assert "'claim-'+d.dataset.ck" in html or '"claim-"+d.dataset.ck' in html
    # The data payload must carry claim_id values we seeded
    assert '"claim_id": "c_abc"' in html or '"claim_id":"c_abc"' in html


# ──────────────────────────────────────────────────────────
# study_id rendered in study header
# ──────────────────────────────────────────────────────────

def test_study_id_displayed(tmp_path):
    """study_id must appear in the study header section."""
    html = _html(tmp_path)
    assert "s_1" in html


# ──────────────────────────────────────────────────────────
# Code chips: grounded → ontology link
# ──────────────────────────────────────────────────────────

def test_grounded_code_chip_has_bioportal_link(tmp_path):
    """MACE (SNOMEDCT crosswalk) must produce a BioPortal link in the HTML."""
    html = _html(tmp_path)
    assert "bioportal.bioontology.org" in html
    # Should contain SNOMEDCT id
    assert "711434002" in html


# ──────────────────────────────────────────────────────────
# Code chips: validated without crosswalk → ✓validated badge
# ──────────────────────────────────────────────────────────

def test_validated_no_crosswalk_badge(tmp_path):
    """validated-nc (no crosswalk entries) must render ✓validated badge."""
    html = _html(tmp_path)
    assert "✓validated" in html


# ──────────────────────────────────────────────────────────
# Code chips: provisional → ⚠provisional badge
# ──────────────────────────────────────────────────────────

def test_provisional_badge(tmp_path):
    """prov-x (provisional) must render ⚠provisional badge."""
    html = _html(tmp_path)
    assert "⚠provisional" in html


# ──────────────────────────────────────────────────────────
# Code chips: uncoded → (uncoded)
# ──────────────────────────────────────────────────────────

def test_uncoded_facet_shows_uncoded(tmp_path):
    """Facet with no code must render (uncoded) in the chip."""
    html = _html(tmp_path)
    assert "(uncoded)" in html


# ──────────────────────────────────────────────────────────
# Code chips: unknown ontology system → plain text, no fabricated link
# ──────────────────────────────────────────────────────────

def test_unknown_ontology_system_plain_text(tmp_path):
    """Unknown crosswalk system must render as plain text, not a fabricated link.

    The chip is client-side rendered.  We verify the RESOLVERS map in the JS
    source does NOT contain UNKNOWNSYS (so no link is fabricated), and that
    the codeChip function emits a plain <span> fallback for unknown systems.
    """
    html = _html(tmp_path)
    # RESOLVERS map must not contain a fabricated UNKNOWNSYS entry
    assert "UNKNOWNSYS" not in html.split("const RESOLVERS")[1].split("};")[0]
    # The fallback branch must use a <span> (not an <a>) for unknown systems
    # Check the codeChip function source contains the plain-span fallback
    assert ": `<span>" in html or ":<span>" in html or "span>${esc(sys)}" in html or "`<span>${esc(sys)}" in html


# ──────────────────────────────────────────────────────────
# XSS: esc() escapes labels
# ──────────────────────────────────────────────────────────

def test_xss_label_escaped(tmp_path):
    """The esc() helper must be present in the JS and used on interpolated text.

    The review UI is client-side rendered.  The raw XSS label lives in the
    JSON data blob (correctly — JSON is safe inside <script type=application/json>
    and generate.py already escapes '</' to '<\\/').  The important thing is
    that the template's JS passes label text through esc() before inserting it
    into innerHTML, so any value arriving from the JSON payload is escaped on
    output.
    """
    html = _html(tmp_path)
    # esc() helper must be defined in the template JS
    assert "function esc(s)" in html
    # esc() must be called on label-like interpolations in field() / codeChip() / head
    assert "esc(f.label" in html or "esc(f?.label" in html
    # The JSON payload's script tag must be escaped: </script> → <\/script>
    # generate.py does this with .replace("<\/", "<\\/") — verify the closing tag is safe
    assert "<\\/script>" in html or r"<\/script>" in html


# ──────────────────────────────────────────────────────────
# Global locator script uses claim_id (not content_key) for anchors
# ──────────────────────────────────────────────────────────

def test_global_locator_uses_claim_id(tmp_path):
    """The search/locator JS must reference claim_id for the anchor element lookup."""
    html = _html(tmp_path)
    # The locator must look up by claim_id anchor
    assert "claim-" in html
    # The locator section of JS must reference claim_id field
    assert "claim_id" in html


# ──────────────────────────────────────────────────────────
# XSS: hl() escapes fulltext before inserting into innerHTML
# ──────────────────────────────────────────────────────────

def test_fulltext_highlight_is_escaped(tmp_path):
    """The hl() function must escape the source text before inserting into innerHTML.

    Verify the hardened hl() body — 'let out = esc(text)' — is present in the
    generated template JS, confirming fulltext evidence strings are HTML-escaped
    before any <mark> highlighting is applied.
    """
    html = _html(tmp_path)
    assert "let out = esc(text)" in html


# ──────────────────────────────────────────────────────────
# XSS: GRADE + RWE innerHTML blocks escape LLM-extracted strings
# ──────────────────────────────────────────────────────────

def test_grade_rwe_blocks_escape_extracted_strings(tmp_path):
    """The gradeDiv/rweDiv innerHTML blocks must pass every LLM-extracted field
    through esc() before insertion.  These blocks interpolate free-text
    extractor output (GRADE overall_certainty/level/reason, RWE
    data_source_name/comparator_type/adjustment) directly into innerHTML;
    without esc() they are a stored-XSS sink fed by ingested-paper text.
    """
    html = _html(tmp_path)
    # GRADE: certainty, per-domain level/reason, absolute effect escaped
    assert "esc(g.overall_certainty)" in html
    assert "esc(g[k].level)" in html
    assert "esc(g[k].reason)" in html
    assert "esc(String(abs.risk_difference))" in html
    # RWE: source / comparator / adjustment escaped
    assert "esc(r.data_source_name)" in html
    assert "esc(r.comparator_type)" in html
    assert "esc(r.confounding_adjustment_method)" in html
