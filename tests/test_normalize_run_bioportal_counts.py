import json
from pathlib import Path
from living_evidence.tools.schema.models import Claim, Facet
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.normalize.crosswalk import FakeCrosswalkClient
from living_evidence.agent.bioportal_normalizer import BioPortalFirstNormalizer
from living_evidence.agent.bioportal import BioPortalCrosswalkClient
from living_evidence.tools.pipeline.normalize_run import run_normalize


def _seed_store(tmp_path):
    """A store with one claim (intervention only) + a vocab_root whose
    interventions entry carries an RXNORM crosswalk but a NON-matching label
    (so the synonym pre-filter misses and the BioPortal layer is exercised)."""
    store = tmp_path / "store"
    (store / "claims").mkdir(parents=True)
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="semaglutide"),
                     outcome=Facet(label="HbA1c"),
                     population=Facet(label="T2D")),
               store / "claims" / "c_1.json")
    vroot = tmp_path / "vocab"
    vroot.mkdir()
    v = Vocab("interventions", path=vroot / "interventions.json",
              entries={"sema": VocabEntry(code="sema", label="Semaglutide injection",
                                          crosswalk={"RXNORM": "1991302"}, status="validated")})
    v.save()
    return store, vroot


def test_run_normalize_surfaces_bioportal_counts(tmp_path):
    store, vroot = _seed_store(tmp_path)
    client = FakeCrosswalkClient(by_term={"semaglutide":
                                          {"RXNORM": "1991302", "ATC": "A10BJ06"}})
    nz = BioPortalFirstNormalizer(client, FakeNormalizer())
    result = run_normalize(store, nz, vocab_root=vroot)
    assert result["bioportal_grounded"] == 1
    assert result["crosswalk_backfilled"] == 0            # frozen run cannot publish
    assert result["crosswalk_backfill_candidates"] == 1   # candidate retained for review
    assert result["bioportal_no_match"] == 2
    assert result["bioportal_fallback_used"] == 2
    assert result["bioportal_unreachable"] == 0
    coverage = result["bioportal_crosswalk_coverage"]
    assert coverage["attempted"] == 3 and coverage["grounded"] == 1
    audit = store / "_audit" / "runs" / result["run_id"] / "bioportal-lookups.json"
    dispositions = {x["final_disposition"] for x in json.loads(audit.read_text())}
    assert dispositions == {"grounded", "valid_no_match"}
    coded = json.loads((store / "claims" / "c_1.json").read_text(encoding="utf-8"))
    assert coded["intervention"]["code"] == "sema"


def test_llm_only_normalizer_omits_bioportal_counts(tmp_path):
    store, vroot = _seed_store(tmp_path)
    result = run_normalize(store, FakeNormalizer(), vocab_root=vroot)
    assert "bioportal_grounded" not in result
    assert "crosswalk_backfilled" not in result


def test_bioportal_run_with_no_lookups_records_zero_coverage(tmp_path):
    store = tmp_path / "store"
    (store / "claims").mkdir(parents=True)
    write_node(Claim(
        claim_id="c_missing", study_id="s_1", frame="PICO",
        intervention=Facet(label="(unspecified)"),
        outcome=Facet(label="(unspecified)"),
        population=Facet(label="(unspecified)"),
    ), store / "claims" / "c_missing.json")
    vroot = tmp_path / "vocab"
    vroot.mkdir()
    normalizer = BioPortalFirstNormalizer(FakeCrosswalkClient(), FakeNormalizer())
    result = run_normalize(store, normalizer, vocab_root=vroot)
    assert result["bioportal_crosswalk_coverage"] == {
        "configured": True, "attempted": 0, "skipped_not_configured": 0,
        "reachable": 0, "grounded": 0,
        "grounded_over_all": None, "grounded_over_reachable": None,
    }
    audit = store / "_audit" / "runs" / result["run_id"] / "bioportal-lookups.json"
    assert json.loads(audit.read_text(encoding="utf-8")) == []


def test_run_audit_distinguishes_service_unreachable_from_valid_no_match(tmp_path):
    store, vroot = _seed_store(tmp_path)
    client = FakeCrosswalkClient(raise_on={"semaglutide"})
    result = run_normalize(
        store, BioPortalFirstNormalizer(client, FakeNormalizer()), vocab_root=vroot)
    assert result["bioportal_unreachable"] == 1
    assert result["bioportal_crosswalk_coverage"]["reachable"] == 2
    audit_path = (store / "_audit" / "runs" / result["run_id"] /
                  "bioportal-lookups.json")
    dispositions = [x["final_disposition"] for x in json.loads(audit_path.read_text())]
    assert "service_unreachable" in dispositions
    assert "valid_no_match" in dispositions


def test_placeholder_key_is_counted_as_not_configured_without_network(tmp_path):
    store, vroot = _seed_store(tmp_path)
    client = BioPortalCrosswalkClient(
        "REPLACE_ME", fetch=lambda *_: (_ for _ in ()).throw(
            AssertionError("network should not be called")))
    result = run_normalize(
        store, BioPortalFirstNormalizer(client, FakeNormalizer()), vocab_root=vroot)
    assert result["bioportal_not_configured"] == 3
    assert result["bioportal_unreachable"] == 0
    assert result["bioportal_crosswalk_coverage"] == {
        "configured": False,
        "attempted": 0,
        "skipped_not_configured": 3,
        "reachable": 0,
        "grounded": 0,
        "grounded_over_all": None,
        "grounded_over_reachable": None,
    }


def test_bioportal_counters_are_per_run_when_normalizer_is_reused(tmp_path):
    store_a, vroot_a = _seed_store(tmp_path / "a")
    store_b, vroot_b = _seed_store(tmp_path / "b")
    client = FakeCrosswalkClient(by_term={"semaglutide": {"RXNORM": "1991302"}})
    normalizer = BioPortalFirstNormalizer(client, FakeNormalizer())
    first = run_normalize(store_a, normalizer, vocab_root=vroot_a)
    second = run_normalize(store_b, normalizer, vocab_root=vroot_b)
    assert first["bioportal_grounded"] == 1
    assert second["bioportal_grounded"] == 1
    assert first["bioportal_no_match"] == 2
    assert second["bioportal_no_match"] == 2
