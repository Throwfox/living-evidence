from living_evidence.tools.find.relevance import mark_excluded
from living_evidence.tools.schema.models import Study, Relevance, VenueType
from living_evidence.tools.schema.mdio import write_md, read_md
from living_evidence.tools.schema.validator import validate_file


def test_study_relevance_defaults_none():
    s = Study(study_id="s_x", venue_type=VenueType.preprint)
    assert s.relevance is None


def test_study_with_relevance_round_trips(tmp_path):
    studies = tmp_path / "studies"
    studies.mkdir()
    s = Study(study_id="s_ab12", venue_type=VenueType.peer_reviewed_journal,
              relevance=Relevance(relevant=True, confidence=0.9,
                                  reason="on-topic for GLP-1 and cancer",
                                  judged_against="GLP-1 RA AND cancer outcomes"))
    path = studies / "s_ab12.json"
    write_md(s, path)
    back = read_md(path)
    assert back.relevance.relevant is True
    assert back.relevance.confidence == 0.9
    assert back.relevance.judged_against == "GLP-1 RA AND cancer outcomes"
    assert validate_file(path) == []


def test_relevance_relevant_may_be_none_for_unjudged():
    r = Relevance(relevant=None, reason="judge unreachable", judged_against="q")
    assert r.relevant is None


def test_relevance_flags_default_empty_and_roundtrips():
    assert Relevance().flags == []
    r = Relevance(relevant=True, flags=["single reviewer (reviewer B unreachable)"])
    assert Relevance.model_validate(r.model_dump()).flags == r.flags


def test_mark_excluded_without_prior_keeps_legacy_reason_exactly():
    r = mark_excluded(None, "preclinical_human", "scope")
    assert r.relevant is False
    assert r.reason == "excluded by study class: preclinical_human"
    assert r.judged_against == "scope"


def test_mark_excluded_preserves_judge_output():
    prior = Relevance(relevant=True, confidence=0.9, reason="on topic",
                      judged_against="s", study_class="synthesis",
                      flags=["x"])
    r = mark_excluded(prior, "synthesis", "fallback", via="reviewer-assessed")
    assert r.relevant is False
    assert r.confidence == 0.9
    assert r.study_class == "synthesis" and r.flags == ["x"]
    assert r.judged_against == "s"                      # prior label wins
    assert r.reason.startswith("excluded by study class: synthesis (reviewer-assessed)")
    assert "| judge: relevant (0.9): on topic" in r.reason


def test_mark_excluded_empty_prior_is_treated_as_no_prior():
    r = mark_excluded(Relevance(), "non_research", "s")
    assert r.reason == "excluded by study class: non_research"


def test_mark_excluded_bare_verdict_is_treated_as_no_prior():
    r = mark_excluded(Relevance(relevant=True), "x", "s")
    assert r.reason == "excluded by study class: x"


def test_mark_excluded_class_only_prior_takes_preserve_path():
    r = mark_excluded(Relevance(relevant=True, study_class="synthesis"), "x", "s")
    assert r.study_class == "synthesis"
    assert "| judge: relevant" in r.reason


def test_mark_excluded_provenance_only_prior_takes_preserve_path():
    r = mark_excluded(Relevance(relevant=True, backend="openrouter", model="m"),
                      "x", "s")
    assert r.backend == "openrouter" and r.model == "m"
    assert "| judge: relevant" in r.reason


def test_unconfirmed_fields_defaults_to_empty_and_round_trips():
    assert Relevance().unconfirmed_fields == []
    r = Relevance(relevant=True, study_class="synthesis", unconfirmed_fields=["study_class"])
    assert Relevance.model_validate(r.model_dump(mode="json")).unconfirmed_fields == ["study_class"]
    # an old stored verdict without the key still loads
    assert Relevance.model_validate({"relevant": True}).unconfirmed_fields == []


def test_mark_excluded_unconfirmed_only_prior_takes_preserve_path():
    r = mark_excluded(Relevance(relevant=True, unconfirmed_fields=["study_class"]), "x", "s")
    assert r.unconfirmed_fields == ["study_class"]
    assert "| judge: relevant" in r.reason
