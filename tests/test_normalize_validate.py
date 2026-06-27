from living_evidence.tools.normalize.validate import validate_controlled_fields
from living_evidence.tools.schema.models import Claim, Facet, Finding, RWEMethods


def _claim(**kw):
    base = dict(claim_id="c_1", study_id="s_1", frame="PICO",
                intervention=Facet(label="i"), outcome=Facet(label="o"),
                population=Facet(label="p"))
    base.update(kw)
    return Claim(**base)


def test_canonical_values_pass():
    c = _claim(finding=Finding(effect="HR"),
               outcome=Facet(label="mace", level="clinical"),
               rwe=RWEMethods(comparator_type="active_comparator"))
    assert validate_controlled_fields(c) == []


def test_out_of_vocab_effect_flags():
    c = _claim(finding=Finding(effect="weird-stat"))
    r = validate_controlled_fields(c)
    assert any("Finding.effect" in x for x in r)


def test_bad_comparator_type_and_level_flag():
    c = _claim(outcome=Facet(label="o", level="made-up"),
               rwe=RWEMethods(comparator_type="prevalent_user"))
    r = validate_controlled_fields(c)
    assert any("comparator_type" in x for x in r)
    assert any("outcome.level" in x for x in r)


def test_absent_values_do_not_flag():
    assert validate_controlled_fields(_claim()) == []
