from living_evidence.tools.review.overlay import _field_is_text, _get_path
from living_evidence.tools.schema.models import Claim, Facet, Finding


def _claim():
    return Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                 intervention=Facet(label="GLP-1 RA"),
                 outcome=Facet(label="enrichment", code="C_enr"),
                 population=Facet(label="T2D"),
                 finding=Finding(effect="OR", value=2.5, direction="increased"))


def test_field_is_text_true_for_label():
    assert _field_is_text(Claim, "outcome.label") is True


def test_field_is_text_false_for_numeric():
    assert _field_is_text(Claim, "finding.value") is False


def test_field_is_text_true_for_optional_str():
    assert _field_is_text(Claim, "finding.direction") is True


def test_field_is_text_false_for_unknown_path():
    assert _field_is_text(Claim, "outcome.lable") is False  # typo -> not a field


def test_get_path_reads_nested_value():
    c = _claim()
    assert _get_path(c, "outcome.label") == "enrichment"
    assert _get_path(c, "outcome.code") == "C_enr"


def test_get_path_missing_segment_is_none():
    c = _claim()
    assert _get_path(c, "comparator.label") is None  # comparator defaults to None
