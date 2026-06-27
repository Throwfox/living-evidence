"""Task 1: per-facet code_meta + lean vocab block in the review HTML payload."""
import json
from pathlib import Path

from living_evidence.tools.review.generate import _claim_payload, generate_review_html
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, VenueType


def _seed(tmp_path: Path) -> Path:
    (tmp_path / "claims").mkdir()
    (tmp_path / "studies").mkdir()
    vroot = tmp_path / "vocab"
    vroot.mkdir()
    (vroot / "outcomes.json").write_text(
        json.dumps([
            {"code": "MACE", "label": "Major adverse cardiovascular events",
             "status": "validated", "crosswalk": {"SNOMEDCT": "711434002"}},
            {"code": "prov-x", "label": "Prov X", "status": "provisional", "crosswalk": {}},
        ]),
        encoding="utf-8",
    )
    for d in ("populations", "interventions", "comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")

    write_node(
        Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
              study_type="primary", title="T", body="x"),
        tmp_path / "studies" / "s_1.json",
    )
    write_node(
        Claim(
            claim_id="c_1",
            study_id="s_1",
            frame="PICO",
            intervention=Facet(label="GLP-1 RA", code="glp1-ra"),
            outcome=Facet(label="MACE", code="MACE"),
            population=Facet(label="T2D", code="t2d"),
            content_key="ck_1",
        ),
        tmp_path / "claims" / "c_1.json",
    )
    return vroot


def _parse_payload(html: str) -> dict:
    start = html.index('<script id="data"')
    raw = html[html.index(">", start) + 1: html.index("</script>", start)]
    return json.loads(raw.replace("<\\/", "</"))


def test_facet_outcome_carries_code_meta_validated(tmp_path):
    """outcome facet for MACE (validated vocab entry) has code_meta with status+crosswalk."""
    vroot = _seed(tmp_path)
    out = generate_review_html(tmp_path, "demo", vocab_root=vroot)
    data = _parse_payload(out.read_text(encoding="utf-8"))
    claim = data["studies"][0]["claims"][0]
    outcome = claim["outcome"]
    assert outcome["code"] == "MACE"
    assert outcome["code_meta"] is not None
    assert outcome["code_meta"]["status"] == "validated"
    assert outcome["code_meta"]["crosswalk"] == {"SNOMEDCT": "711434002"}


def test_facet_no_code_meta_when_code_absent(tmp_path):
    """facet without a code gets code_meta: null."""
    vroot = _seed(tmp_path)
    out = generate_review_html(tmp_path, "demo", vocab_root=vroot)
    data = _parse_payload(out.read_text(encoding="utf-8"))
    claim = data["studies"][0]["claims"][0]
    # comparator was not set on the claim
    assert claim["comparator"] is None


def test_facet_code_not_in_vocab_gets_null_code_meta(tmp_path):
    """facet whose code is not in the vocab still serializes, code_meta=null."""
    vroot = _seed(tmp_path)
    # intervention code 'glp1-ra' is not in the empty interventions.json
    out = generate_review_html(tmp_path, "demo", vocab_root=vroot)
    data = _parse_payload(out.read_text(encoding="utf-8"))
    claim = data["studies"][0]["claims"][0]
    intervention = claim["intervention"]
    assert intervention["code"] == "glp1-ra"
    assert intervention["code_meta"] is None


def test_payload_carries_vocab_block(tmp_path):
    """Top-level payload has a 'vocab' key with per-dimension lists."""
    vroot = _seed(tmp_path)
    out = generate_review_html(tmp_path, "demo", vocab_root=vroot)
    data = _parse_payload(out.read_text(encoding="utf-8"))
    assert "vocab" in data
    vocab = data["vocab"]
    for dim in ("populations", "interventions", "comparators", "outcomes"):
        assert dim in vocab, f"missing dimension: {dim}"
    # outcomes has two entries seeded above
    outcomes = vocab["outcomes"]
    assert len(outcomes) == 2
    mace = next(e for e in outcomes if e["code"] == "MACE")
    assert mace["status"] == "validated"
    assert mace["crosswalk"] == {"SNOMEDCT": "711434002"}


def test_claim_payload_preserves_existing_keys(tmp_path):
    """Existing payload keys (finding, grade, rwe, code_status, etc.) are still present."""
    vroot = _seed(tmp_path)
    out = generate_review_html(tmp_path, "demo", vocab_root=vroot)
    data = _parse_payload(out.read_text(encoding="utf-8"))
    claim = data["studies"][0]["claims"][0]
    # These keys must still exist even though they may be None
    for key in ("finding", "grade", "rwe", "code_status", "needs_review",
                "content_key", "claim_id", "study_id"):
        assert key in claim, f"missing key: {key}"


def test_claim_payload_meta_optional():
    """_claim_payload works with no meta_by_dim arg (queue.py single-arg callers)."""
    c = Claim(
        claim_id="c_opt",
        study_id="s_opt",
        frame="PICO",
        intervention=Facet(label="GLP-1 RA"),
        outcome=Facet(label="MACE", code="MACE"),
        population=Facet(label="T2D"),
        content_key="ck_opt",
    )
    payload = _claim_payload(c)
    # All core keys must be present
    for key in ("claim_id", "study_id", "finding", "code_status"):
        assert key in payload, f"missing key: {key}"
    # outcome.code_meta must be None when no vocab meta is supplied
    assert payload["outcome"] is not None
    assert payload["outcome"]["code_meta"] is None
