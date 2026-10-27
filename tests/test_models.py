from living_evidence.tools.schema.models import (
    StudySystem, VenueType, Facet, Estimand, DataAsset, Finding,
    Mismatch, StudySystemDistance, Provenance, SourceMember, QuestionKey,
)


def test_facet_minimal_label_only():
    f = Facet(label="semaglutide")
    assert f.label == "semaglutide"
    assert f.code is None
    assert f.confidence is None


def test_facet_full():
    f = Facet(label="incident CRC", code="MeSH:D015179", level="clinical",
              quote="...", confidence=0.9)
    assert f.code == "MeSH:D015179"
    assert f.level == "clinical"


def test_enums_have_expected_values():
    assert StudySystem.human.value == "human"
    assert StudySystem.in_vivo.value == "in-vivo"
    assert VenueType.peer_reviewed_journal.value == "peer-reviewed-journal"


def test_mismatch_defaults_empty_flags():
    m = Mismatch(study_system=StudySystemDistance(khoury="T3"))
    assert m.flags == []
    assert m.population is None
    assert m.study_system.khoury == "T3"


def test_finding_ci_is_list_of_floats():
    fnd = Finding(effect="HR", value=0.85, ci=[0.70, 1.03], direction="protective")
    assert fnd.ci == [0.70, 1.03]


def test_source_member_carries_source_and_venue_type():
    sm = SourceMember(source="pubmed", venue_type="peer-reviewed-journal",
                      id="pmid:12345678", date="2024")
    assert sm.source == "pubmed"
    assert sm.venue_type == "peer-reviewed-journal"
    assert sm.id == "pmid:12345678"


from living_evidence.tools.schema.models import (
    Study, Claim, CanonicalQuestion, NODE_MODELS, LifecycleStatus,
)


def test_study_defaults():
    s = Study(study_id="s_ab12", venue_type=VenueType.peer_reviewed_journal)
    assert s.node_type == "study"
    assert s.study_type is None
    assert s.study_system is None
    assert s.version == 1
    assert s.claims == []
    assert s.identifiers == {}
    assert s.lifecycle_status == LifecycleStatus.found


def test_claim_requires_core_facets():
    c = Claim(claim_id="c_ab12", study_id="s_ab12", frame="PICO+estimand",
              intervention=Facet(label="semaglutide"),
              outcome=Facet(label="incident CRC"),
              population=Facet(label="T2D adults"))
    assert c.node_type == "claim"
    assert c.rob_rating is None
    assert c.grade_certainty is None
    assert c.answers == []


def test_canonical_question_status_default_provisional():
    q = CanonicalQuestion(question_id="q_ab12",
                          key=QuestionKey(study_system=StudySystem.human),
                          label="Semaglutide vs placebo on incident CRC in T2D adults")
    assert q.status == "provisional"
    assert q.code_validation_status == "provisional"
    assert q.completeness_status == "incomplete"
    assert q.formal_synthesis_eligible is False
    assert q.answered_by == []


def test_node_models_registry_maps_node_type():
    assert NODE_MODELS["study"] is Study
    assert NODE_MODELS["claim"] is Claim
    assert NODE_MODELS["canonical_question"] is CanonicalQuestion
