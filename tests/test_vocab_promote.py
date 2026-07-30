# tests/test_vocab_promote.py
import json
from pathlib import Path
from living_evidence.tools.normalize.promote import apply_vocab_edits
from living_evidence.tools.normalize.vocab import Vocab


def _vroot(tmp_path, outcomes):
    v = tmp_path / "vocab"; v.mkdir()
    (v / "outcomes.json").write_text(json.dumps(outcomes), encoding="utf-8")
    return v


def test_dry_run_writes_nothing(tmp_path):
    v = _vroot(tmp_path, [{"code": "p1", "label": "Prov one", "status": "provisional", "crosswalk": {}}])
    before = (v / "outcomes.json").read_text(encoding="utf-8")
    out = apply_vocab_edits({"outcomes": {"p1": {"promote": True}}}, vocab_root=v, apply=False)
    assert (v / "outcomes.json").read_text(encoding="utf-8") == before        # untouched
    assert out["promoted"] == 1 and out["diff"]


def test_promote_sets_validated(tmp_path):
    v = _vroot(tmp_path, [{"code": "p1", "label": "Prov one", "status": "provisional", "crosswalk": {}}])
    apply_vocab_edits({"outcomes": {"p1": {"promote": True}}}, vocab_root=v, apply=True, now="T1")
    e = Vocab.load("outcomes", root=v).entries["p1"]
    assert e.status == "validated"
    assert (v / ".backups" / "outcomes-T1.json").exists()      # snapshot taken


def test_relabel_changes_label_keeps_code(tmp_path):
    v = _vroot(tmp_path, [{"code": "p1", "label": "old", "status": "provisional", "crosswalk": {}}])
    apply_vocab_edits({"outcomes": {"p1": {"label": "CD8+ T cell enrichment"}}}, vocab_root=v, apply=True, now="T1")
    e = Vocab.load("outcomes", root=v).entries["p1"]
    assert e.label == "CD8+ T cell enrichment" and e.code == "p1"


def test_merge_folds_synonyms_and_deletes(tmp_path):
    v = _vroot(tmp_path, [
        {"code": "tgt", "label": "Target", "status": "validated", "crosswalk": {}, "synonyms": []},
        {"code": "p1", "label": "Prov one", "status": "provisional", "crosswalk": {}, "synonyms": ["alt one"]}])
    out = apply_vocab_edits({"outcomes": {"p1": {"merge_into": "tgt"}}}, vocab_root=v, apply=True, now="T1")
    voc = Vocab.load("outcomes", root=v)
    assert "p1" not in voc.entries                              # provisional deleted
    syn = voc.entries["tgt"].synonyms
    assert "Prov one" in syn and "alt one" in syn               # folded
    assert out["merged"] == 1


def test_refuse_validated_edit(tmp_path):
    v = _vroot(tmp_path, [{"code": "v1", "label": "Val", "status": "validated", "crosswalk": {}}])
    out = apply_vocab_edits({"outcomes": {"v1": {"label": "x"}}}, vocab_root=v, apply=True, now="T1")
    assert out["skipped"] == 1 and out["relabeled"] == 0
    assert Vocab.load("outcomes", root=v).entries["v1"].label == "Val"


def test_merge_missing_target_skipped(tmp_path):
    v = _vroot(tmp_path, [{"code": "p1", "label": "P", "status": "provisional", "crosswalk": {}}])
    out = apply_vocab_edits({"outcomes": {"p1": {"merge_into": "nope"}}}, vocab_root=v, apply=True, now="T1")
    assert out["skipped"] == 1 and out["merged"] == 0


def test_collision_rejected(tmp_path):
    v = _vroot(tmp_path, [
        {"code": "other", "label": "Taken", "status": "validated", "crosswalk": {}, "synonyms": []},
        {"code": "p1", "label": "P", "status": "provisional", "crosswalk": {}}])
    out = apply_vocab_edits({"outcomes": {"p1": {"label": "taken"}}}, vocab_root=v, apply=True, now="T1")
    assert out["skipped"] == 1 and out["relabeled"] == 0        # label collides (casefold) with 'other'


def test_unknown_dim_and_code_skipped_idempotent(tmp_path):
    v = _vroot(tmp_path, [{"code": "p1", "label": "P", "status": "provisional", "crosswalk": {}}])
    apply_vocab_edits({"outcomes": {"p1": {"promote": True}}}, vocab_root=v, apply=True, now="T1")
    out = apply_vocab_edits({"outcomes": {"p1": {"promote": True}, "ghost": {"promote": True}}},
                            vocab_root=v, apply=True, now="T2")
    assert out["promoted"] == 0 and out["skipped"] >= 1         # already validated + unknown code


def test_merge_target_relabeled_same_file_ordering(tmp_path):
    # merge appears BEFORE its target's relabel in the edits dict; merges must be
    # processed last so the fold sees the target's final state (no ordering bug).
    v = _vroot(tmp_path, [
        {"code": "tgt", "label": "old target", "status": "provisional", "crosswalk": {}, "synonyms": []},
        {"code": "p1", "label": "prov one", "status": "provisional", "crosswalk": {}, "synonyms": []}])
    edits = {"outcomes": {
        "p1": {"merge_into": "tgt"},                # merge listed FIRST
        "tgt": {"label": "new target", "promote": True}}}  # target relabel+promote listed AFTER
    out = apply_vocab_edits(edits, vocab_root=v, apply=True, now="T1")
    voc = Vocab.load("outcomes", root=v)
    assert "p1" not in voc.entries                  # provisional merged away
    assert voc.entries["tgt"].label == "new target" # relabel applied
    assert voc.entries["tgt"].status == "validated" # promote applied
    assert "prov one" in voc.entries["tgt"].synonyms  # folded
    assert out["merged"] == 1 and out["relabeled"] == 1 and out["promoted"] == 1


def test_promote_only_counts_impacted_claims(tmp_path):
    # Regression: the promote branch skipped touched_codes, so a promote-only
    # edit reported impacted_claims=0 even though claims carry the code.
    v = _vroot(tmp_path, [{"code": "p1", "label": "Prov one", "status": "provisional", "crosswalk": {}}])
    claims = tmp_path / "stores" / "demo" / "claims"; claims.mkdir(parents=True)
    (claims / "c_1.json").write_text(json.dumps({"outcome": {"code": "p1"}}), encoding="utf-8")
    out = apply_vocab_edits({"outcomes": {"p1": {"promote": True}}}, vocab_root=v, apply=True, now="T1")
    assert out["promoted"] == 1
    assert out["impacted_claims"] == 1
