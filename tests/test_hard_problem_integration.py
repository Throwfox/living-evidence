import json

from living_evidence.tools.canonical.rollup import build_canonical_questions
from living_evidence.tools.claims.hierarchy import (
    attach_hierarchy, build_hierarchy_nodes, hierarchy_integrity, pooling_set_assessment,
)
from living_evidence.tools.extract.claims import build_claims
from living_evidence.tools.normalize.semantic_registry import (
    build_semantic_release, graph_integrity, occurrence_migration_dry_run,
)
from living_evidence.tools.pipeline.normalize_run import run_normalize
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import (
    EvidenceSpan, Study, StudySystem, VenueType, Verification,
)


class NeverCalledNormalizer:
    cache_identity = "never-called"
    prompt_version = "never-called-v1"

    def normalize(self, *args, **kwargs):
        raise AssertionError("exact vocabulary matches must not call the model")


def _vocab(tmp_path):
    root = tmp_path / "vocab"
    root.mkdir()
    values = {
        "populations": [("adults", "Adults")],
        "interventions": [("drug-a", "Drug A"), ("drug-b", "Drug B"),
                          ("drug-c", "Drug C")],
        "comparators": [("placebo", "Placebo")],
        "outcomes": [("cancer", "Cancer incidence")],
        "data_sources": [], "confounders": [],
    }
    for dimension, rows in values.items():
        payload = [{"code": code, "label": label, "status": "validated"}
                   for code, label in rows]
        (root / f"{dimension}.json").write_text(json.dumps(payload), encoding="utf-8")
    return root


def _draft(intervention, time_frame, estimator, value, *, scope="protocol_specific"):
    return {
        "claim_relevance": {"disposition": scope, "reason": "fixture decision"},
        "population": {"label": "Adults", "quote": "adults", "confidence": 1.0},
        "intervention": {"label": intervention, "quote": intervention, "confidence": 1.0},
        "comparator": {"label": "Placebo", "quote": "placebo", "confidence": 1.0},
        "outcome": {"label": "Cancer incidence", "quote": "cancer", "confidence": 1.0},
        "finding": ({"effect": "HR", "value": value, "quote": f"HR {value}"}
                    if isinstance(value, (int, float)) else value),
        "estimand": {"causal_contrast": "ITT", "time_frame": time_frame,
                     "outcome_measure": "incidence", "analysis_population": "ITT",
                     "population_summary_measure": "hazard ratio"},
        "estimate_attributes": {
            "analysis_id": estimator, "arm_ids": [intervention, "shared-placebo"],
            "shared_control_id": "shared-placebo", "comparison_direction": "drug_vs_placebo",
            "analysis_population": "ITT", "estimator": estimator,
            "time_frame": time_frame, "outcome_measure": "incidence",
        },
    }


def test_integrated_hierarchy_normalization_semantics_and_pooling_gate(tmp_path):
    store, root = tmp_path / "store", _vocab(tmp_path)
    (store / "claims").mkdir(parents=True)
    (store / "studies").mkdir()
    study = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                  study_system=StudySystem.human, claims=[])
    drafts = [
        _draft("Drug A", "1 year", "primary", 0.80),
        _draft("Drug A", "1 year", "sensitivity", 0.82),
        _draft("Drug A", "5 years", "primary", 0.75),
        _draft("Drug B", "1 year", "primary", 0.90),
        _draft("Drug C", "1 year", "primary", 1.10, scope="out_of_scope"),
        _draft("Drug A", "2 years", "qualitative", {"quote": "no cancer observed"}),
        _draft("Drug A", "3 years", "incomplete", None),
    ]
    claims = build_claims("s_1", drafts, scope="GLP-1 and cancer")
    claims = [attach_hierarchy(claim.model_copy(update={
        "extraction_check": Verification(status="verified", cause="supported"),
        "evidence": ([EvidenceSpan(
            field="finding", quote=claim.finding.quote, chunk_id="ch_1",
            document_sha256="doc", start_char=0,
            end_char=len(claim.finding.quote), valid=True)]
            if claim.finding and claim.finding.quote else []),
    })) for claim in claims]
    for claim in claims:
        write_node(claim, store / "claims" / f"{claim.claim_id}.json")
    study = study.model_copy(update={"claims": [claim.claim_id for claim in claims]})
    write_node(study, store / "studies" / "s_1.json")
    families, estimands = build_hierarchy_nodes(claims)
    (store / "claim_families").mkdir()
    (store / "estimands").mkdir()
    for node in families:
        write_node(node, store / "claim_families" / f"{node.claim_family_id}.json")
    for node in estimands:
        write_node(node, store / "estimands" / f"{node.estimand_id}.json")

    normalized = run_normalize(store, NeverCalledNormalizer(), vocab_root=root)
    normalized_claims = [read_node(path) for path in (store / "claims").glob("c_*.json")]
    assert all(attach_hierarchy(claim).estimate_id == claim.estimate_id
               for claim in normalized_claims)
    canonical = build_canonical_questions(store, vocab_root=root)
    questions = [read_node(path) for path in (store / "canonical_question").glob("q_*.json")]
    drug_a = next(q for q in questions if q.key.intervention == "drug-a")
    release = build_semantic_release(root)
    migration = occurrence_migration_dry_run(store, release)

    assert normalized["completion_gate_passed"] is True
    assert canonical["included_quantitative_claims"] == 4
    assert len(families) == 1 and len(estimands) == 6
    assert len(drug_a.answered_by) == 3 and len(drug_a.quantitative_groups) == 2
    assert hierarchy_integrity(store)["passed"] is True
    assert graph_integrity(release)["passed"] is True
    assert migration["claims_mutated"] is False
    dependency = pooling_set_assessment([claims[0], claims[3]])
    assert dependency["naive_independence_allowed"] is False
    assert families[0].disposition_summary["relevance:out_of_scope"] == 1
    assert families[0].disposition_summary["content:insufficient_content"] == 1
    assert canonical["included_narrative_claims"] == 1
