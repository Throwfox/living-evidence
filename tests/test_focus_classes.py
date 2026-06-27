from living_evidence.tools.sources.design import resolve_excluded_tiers, FOCUS_PRESETS
from living_evidence.tools.mismatch.compute import khoury_tier


def test_rwd_keeps_only_observational():
    excl = resolve_excluded_tiers("rwd")
    assert "observational" not in excl
    for c in ("interventional", "synthesis", "preclinical_human",
              "preclinical_animal", "basic_invitro", "non_research"):
        assert c in excl


def test_all_keeps_observational_interventional_synthesis():
    excl = resolve_excluded_tiers("all")
    for c in ("observational", "interventional", "synthesis"):
        assert c not in excl
    for c in ("preclinical_human", "preclinical_animal", "basic_invitro", "non_research"):
        assert c in excl


def test_khoury_on_classes():
    # translational spectrum keyed on study_class
    assert khoury_tier("preclinical_animal") <= 1
    assert khoury_tier("preclinical_human") <= 1
    assert khoury_tier("interventional") == 2
    assert khoury_tier("observational") == 3
    assert khoury_tier("synthesis") == 4
    assert khoury_tier(None) == 3
