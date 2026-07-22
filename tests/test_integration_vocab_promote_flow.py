import json
from living_evidence.tools.normalize.promote import apply_vocab_edits
from living_evidence.tools.pipeline.normalize_run import run_normalize
from living_evidence.tools.canonical.rollup import build_canonical_questions
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, VenueType


def _vocab(vroot, outcomes):
    vroot.mkdir(exist_ok=True)
    (vroot / "outcomes.json").write_text(json.dumps(outcomes), encoding="utf-8")
    for d in ("interventions", "populations", "comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")


def _study(tmp_path):
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     title="T", identifiers={"pmid": "1"}),
               tmp_path / "studies" / "s_1.json")


def test_promote_then_renormalize_validates(tmp_path):
    (tmp_path / "claims").mkdir(); (tmp_path / "studies").mkdir()
    vroot = tmp_path / "vocab"
    _vocab(vroot, [{"code": "p-out", "label": "prov outcome", "status": "provisional",
                    "synonyms": ["prov outcome"], "crosswalk": {}}])
    _study(tmp_path)
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="prov outcome", code="p-out"),
                     population=Facet(label="p"), code_status="provisional", content_key="ck_1"),
               tmp_path / "claims" / "c_1.json")
    apply_vocab_edits({"outcomes": {"p-out": {"promote": True}}}, vocab_root=vroot, apply=True, now="T1")
    run_normalize(tmp_path, FakeNormalizer(), vocab_root=vroot)
    c = read_node(tmp_path / "claims" / "c_1.json")
    assert c.outcome.code == "p-out" and c.code_status == "validated"


def test_merge_then_renormalize_recodes_and_no_orphan(tmp_path):
    (tmp_path / "claims").mkdir(); (tmp_path / "studies").mkdir()
    vroot = tmp_path / "vocab"
    _vocab(vroot, [
        {"code": "tgt", "label": "target outcome", "status": "validated", "synonyms": [], "crosswalk": {}},
        {"code": "p-out", "label": "prov outcome", "status": "provisional",
         "synonyms": ["prov outcome"], "crosswalk": {}}])
    _study(tmp_path)
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="prov outcome", code="p-out"),
                     population=Facet(label="p"), code_status="provisional", content_key="ck_1"),
               tmp_path / "claims" / "c_1.json")
    build_canonical_questions(tmp_path)                       # creates a q_ keyed on p-out
    apply_vocab_edits({"outcomes": {"p-out": {"merge_into": "tgt"}}}, vocab_root=vroot, apply=True, now="T1")
    run_normalize(tmp_path, FakeNormalizer(), vocab_root=vroot)
    build_canonical_questions(tmp_path)                       # clean rebuild
    c = read_node(tmp_path / "claims" / "c_1.json")
    assert c.outcome.code == "tgt"                            # label folded into tgt -> re-coded
    qids = [json.loads(q.read_text(encoding="utf-8"))["key"]["outcome"]
            for q in (tmp_path / "canonical_question").glob("q_*.json")]
    assert "p-out" not in qids and "tgt" in qids              # no orphan; question re-keyed
