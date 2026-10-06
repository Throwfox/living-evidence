import json

from living_evidence.tools.normalize.semantic_registry import (
    add_scored_candidates, apply_relation_reviews, assess_occurrence_role, build_semantic_release,
    calibration_report, compositional_assessment, graph_integrity, inventory_report,
    make_reference_sample, occurrence_migration_dry_run, project_dimensions,
    separate_context_qualifiers, write_review_package,
    DimensionBinding, SemanticRelation,
)
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, ClaimRelevance, Facet
from living_evidence.tools.normalize.governance import ProposalPool, vocabulary_identity
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry


def _root(tmp_path, values):
    root = tmp_path / "vocab"
    root.mkdir(parents=True)
    for dimension in ("populations", "interventions", "comparators", "outcomes",
                      "data_sources", "confounders"):
        (root / f"{dimension}.json").write_text(
            json.dumps(values.get(dimension, [])), encoding="utf-8")
    return root


def test_same_external_concept_can_have_intervention_and_comparator_roles(tmp_path):
    entry = {"code": "semaglutide", "label": "Semaglutide",
             "crosswalk": {"rxnorm": "1991302"}, "status": "validated"}
    root = _root(tmp_path, {"interventions": [entry], "comparators": [entry]})
    release = build_semantic_release(root)
    concept_ids = {binding.concept_id for binding in release.bindings
                   if binding.code == "semaglutide"}
    roles = {binding.dimension for binding in release.bindings
             if binding.code == "semaglutide"}
    assert len(concept_ids) == 1
    assert roles == {"interventions", "comparators"}


def test_same_words_without_external_id_are_candidates_not_automatic_merge(tmp_path):
    root = _root(tmp_path, {
        "outcomes": [{"code": "hypo-o", "label": "Hypoglycemia"}],
        "confounders": [{"code": "hypo-c", "label": "Hypoglycemia"}],
    })
    release = build_semantic_release(root)
    assert len(release.concepts) == 2
    relation = release.relations[0]
    assert relation.relation == "close" and relation.status == "review_pending"
    reviewed = apply_relation_reviews(release, {
        relation.relation_id: {"relation": "related", "reviewer": "tester"}})
    assert reviewed.relations[0].relation == "related"
    assert reviewed.publication_enabled is False


def test_composite_stays_reviewable_and_package_cannot_publish(tmp_path):
    assessment = compositional_assessment(VocabEntry(
        code="cvd", label="Cardiovascular death and myocardial infarction"))
    assert assessment["is_composite_candidate"] is True
    assert assessment["automatic_publication_allowed"] is False
    root = _root(tmp_path, {})
    release = build_semantic_release(root)
    payload = write_review_package(tmp_path / "review.json", release)
    assert payload["publication_enabled"] is False
    assert payload["safety"]["blind_transitive_closure"] is False


def test_inventory_includes_legacy_and_new_provisionals(tmp_path):
    baseline = _root(tmp_path / "baseline", {
        "outcomes": [{"code": "old", "label": "Old", "status": "provisional"},
                     {"code": "valid", "label": "Valid", "status": "validated"}]})
    snapshot = _root(tmp_path / "snapshot", {
        "outcomes": [{"code": "old", "label": "Old", "status": "provisional"},
                     {"code": "valid", "label": "Valid", "status": "validated"},
                     {"code": "new", "label": "New", "status": "provisional"}]})
    report = inventory_report(snapshot, baseline)
    assert report["totals"]["provisional"] == 2
    assert report["totals"]["legacy_provisional"] == 1
    assert report["totals"]["run_addition"] == 1
    legacy = next(row for row in report["entries"] if row["code"] == "old")
    assert legacy["legacy_provenance_unknown"] is True


def test_projection_is_stable_and_dry_run_preserves_claim_codes(tmp_path):
    root = _root(tmp_path, {"outcomes": [
        {"code": "cancer", "label": "Cancer", "status": "validated"}]})
    release = build_semantic_release(root)
    assert project_dimensions(release) == project_dimensions(release)
    assert graph_integrity(release)["passed"] is True
    store = tmp_path / "store"
    (store / "claims").mkdir(parents=True)
    claim = Claim(
        claim_id="c_1", study_id="s_1", frame="PICO",
        population=Facet(label="Adults"), intervention=Facet(label="Drug"),
        outcome=Facet(label="Cancer", code="cancer"),
        relevance=ClaimRelevance(disposition="protocol_specific", reason="scope"))
    write_node(claim, store / "claims" / "c_1.json")
    before = (store / "claims" / "c_1.json").read_bytes()
    result = occurrence_migration_dry_run(store, release)
    assert result["claims_mutated"] is False
    assert (store / "claims" / "c_1.json").read_bytes() == before
    assert result["occurrences"][0]["original_code"] == "cancer"


def test_wrong_role_recommendations_are_contextual_and_non_destructive():
    citation = assess_occurrence_role(
        "John et al. (33)", "data_sources", field_path="rwe.data_source_name")
    threshold = assess_occurrence_role(
        "M-protein >=15 g/L", "interventions", field_path="intervention")
    drug_comparator = assess_occurrence_role(
        "Semaglutide", "comparators", field_path="comparator")
    assert citation["disposition"] == threshold["disposition"] == "wrong_role"
    assert drug_comparator["disposition"] == "insufficient_information"
    assert all(row["claim_deleted"] is False for row in
               (citation, threshold, drug_comparator))


def test_cross_role_same_label_is_not_quarantined_as_a_collision(tmp_path):
    root = _root(tmp_path, {"interventions": [
        {"code": "semaglutide", "label": "Semaglutide", "status": "validated"}]})
    dimensions = ("populations", "interventions", "comparators", "outcomes",
                  "data_sources", "confounders")
    vocabs = {dimension: Vocab.load(dimension, root=root, read_only=True)
              for dimension in dimensions}
    pool = ProposalPool(tmp_path / "pool.json", pool_id="pool",
                        base_vocabulary=vocabulary_identity(root), vocabs=vocabs)
    result = pool.admit(
        {"code": "semaglutide", "label": "Semaglutide"},
        dimension="comparators", source_label="Semaglutide",
        decision_identity={"decision_policy_version": "test"},
        occurrence={"claim_id": "c_1", "claim_identity": "c_1",
                    "field_path": "comparator", "work_key": "w_1"})
    assert result["disposition"] == "proposed"
    assert next(iter(pool.records.values()))["status"] == "review_pending"


def test_outcome_context_qualifier_does_not_become_global_concept_automatically():
    first = separate_context_qualifiers(
        "Breast cancer incidence in BMI 30-39", "outcomes")
    second = separate_context_qualifiers(
        "Breast cancer incidence in BMI >=40", "outcomes")
    assert first["concept_label_candidate"] == second["concept_label_candidate"]
    assert first["qualifiers"] != second["qualifiers"]
    assert first["automatic_publication_allowed"] is False


def test_calibration_scaffold_is_blinded_and_cannot_enable_automation(tmp_path):
    root = _root(tmp_path, {"outcomes": [
        {"code": "candidate", "label": "Candidate", "status": "provisional"}]})
    release = build_semantic_release(root)
    sample = make_reference_sample(release, per_dimension=2)
    assert sample["items"][0]["model_recommendation_hidden"] is True
    report = calibration_report(sample, {})
    assert report["evaluated"] == 0
    assert report["publication_enabled"] is False
    assert report["global_threshold_declared_safe"] is False


def test_close_edges_do_not_create_transitive_exact_cluster(tmp_path):
    root = _root(tmp_path, {"outcomes": [
        {"code": "a", "label": "A"}, {"code": "b", "label": "B"},
        {"code": "c", "label": "C"}]})
    release = build_semantic_release(root)
    ids = [concept.concept_id for concept in release.concepts]
    release.relations = [
        SemanticRelation(relation_id="ab", source_concept_id=ids[0],
                         target_concept_id=ids[1], relation="close"),
        SemanticRelation(relation_id="bc", source_concept_id=ids[1],
                         target_concept_id=ids[2], relation="close"),
    ]
    assert graph_integrity(release)["passed"] is True
    assert all(relation.relation != "exact" for relation in release.relations)


def test_one_to_many_mapping_never_chooses_first_target(tmp_path):
    root = _root(tmp_path, {"outcomes": [
        {"code": "ambiguous", "label": "Ambiguous"}]})
    release = build_semantic_release(root)
    original = release.bindings[0]
    second_concept = release.concepts[0].model_copy(
        update={"concept_id": "cx_second", "preferred_label": "Other meaning"})
    release.concepts.append(second_concept)
    release.bindings.append(DimensionBinding(
        binding_id="vb_second", concept_id="cx_second", dimension="outcomes",
        code=original.code, status="provisional"))
    store = tmp_path / "store"
    (store / "claims").mkdir(parents=True)
    write_node(Claim(
        claim_id="c_1", study_id="s_1", frame="PICO",
        population=Facet(label="Adults"), intervention=Facet(label="Drug"),
        outcome=Facet(label="Ambiguous", code="ambiguous"),
        relevance=ClaimRelevance(disposition="protocol_specific", reason="scope")),
        store / "claims" / "c_1.json")
    result = occurrence_migration_dry_run(store, release)
    row = result["occurrences"][0]
    assert row["status"] == "review_pending"
    assert row["target_binding_id"] is None
    assert graph_integrity(release)["passed"] is False


def test_embedding_and_ontology_results_remain_candidates(tmp_path):
    root = _root(tmp_path, {"outcomes": [
        {"code": "a", "label": "A"}, {"code": "b", "label": "B"}]})
    release = build_semantic_release(root)
    a, b = [concept.concept_id for concept in release.concepts]
    updated = add_scored_candidates(release, [{
        "method": "embedding", "source_concept_id": a, "target_concept_id": b,
        "relation": "close", "score": 0.99,
    }])
    candidate = next(row for row in updated.relations
                     if row.candidate_method == "embedding")
    assert candidate.status == "review_pending"
    assert updated.publication_enabled is False
