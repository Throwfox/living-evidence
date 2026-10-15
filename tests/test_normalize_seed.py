from pathlib import Path
from living_evidence.tools.normalize.seed import collect_labels, seed_vocab
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet


def _store(tmp_path):
    (tmp_path / "claims").mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    for d in ("outcomes","interventions","populations","comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="MACE"),
                     population=Facet(label="T2D")), tmp_path / "claims" / "c_1.json")
    write_node(Claim(claim_id="c_2", study_id="s_1", frame="PICO",
                     intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="(unspecified)"),
                     population=Facet(label="T2D")), tmp_path / "claims" / "c_2.json")
    return tmp_path, vroot


def test_collect_labels_distinct_excludes_placeholder(tmp_path):
    store, _ = _store(tmp_path)
    labels = collect_labels(store)
    assert labels["outcomes"] == ["MACE"]                 # (unspecified) excluded
    assert labels["interventions"] == ["GLP-1 RA"]        # distinct (deduped)
    assert sorted(labels["populations"]) == ["T2D"]


def test_seed_pools_proposals_without_clobbering_or_publishing(tmp_path):
    store, vroot = _store(tmp_path)
    # pre-seed a validated outcome that must NOT be overwritten
    v = Vocab.load("outcomes", root=vroot)
    v.add_provisional(VocabEntry(code="MACE", label="MACE", status="validated")); v.save()

    def clusterer(labels, dimension):
        return [VocabEntry(code=l.lower().replace(" ", "-"), label=l, synonyms=[l]) for l in labels]

    before = {path.name: path.read_bytes() for path in vroot.glob("*.json")}
    res = seed_vocab(store, clusterer, vocab_root=vroot)
    out = Vocab.load("outcomes", root=vroot)
    assert out.entries["MACE"].status == "validated"      # untouched
    assert res["interventions"] >= 1
    assert {path.name: path.read_bytes() for path in vroot.glob("*.json")} == before
    assert res["published_vocabulary_unchanged"] is True
    assert res["proposal_pool"]["records"] >= 1
