from living_evidence.tools.sources.design import (
    FOCUS_PRESETS, DEFAULT_FOCUS, resolve_excluded_tiers, resolve_focus_name,
)

_RWD_EXCL = frozenset({"interventional", "synthesis", "preclinical_human",
                        "preclinical_animal", "basic_invitro", "non_research"})
_ALL_EXCL = frozenset({"preclinical_human", "preclinical_animal",
                        "basic_invitro", "non_research"})


def test_presets():
    assert DEFAULT_FOCUS == "rwd"
    assert FOCUS_PRESETS["rwd"] == _RWD_EXCL
    assert FOCUS_PRESETS["all"] == _ALL_EXCL


def test_resolve_excluded_tiers_precedence():
    # explicit wins
    assert resolve_excluded_tiers("rwd", {"editorial"}) == {"editorial"}
    # named focus
    assert resolve_excluded_tiers("all", None) == _ALL_EXCL
    assert resolve_excluded_tiers("rwd", None) == _RWD_EXCL
    # None -> default rwd
    assert resolve_excluded_tiers(None, None) == FOCUS_PRESETS["rwd"]
    # unknown focus -> default rwd (never crash)
    assert resolve_excluded_tiers("bogus", None) == FOCUS_PRESETS["rwd"]


def test_resolve_focus_name():
    assert resolve_focus_name(None, None) == "rwd"
    assert resolve_focus_name("all", None) == "all"
    assert resolve_focus_name("rwd", None) == "rwd"
    # explicit override -> treated as 'all' for the trial-fetch decision
    assert resolve_focus_name("rwd", {"editorial"}) == "all"


def test_missing_design_screen_defaults_rwd():
    # A config.json with no design_screen block (or an empty one) resolves to
    # the rwd preset — the new default for backward-compat configs.
    ds = {}  # config.json with no design_screen
    explicit = set(ds["excluded_tiers"]) if "excluded_tiers" in ds else None
    focus = None or ds.get("focus")
    assert resolve_excluded_tiers(focus, explicit) == FOCUS_PRESETS["rwd"]
