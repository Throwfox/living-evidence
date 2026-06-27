from living_evidence.agent.openrouter_extractor import _system_for


def test_rct_tier_block_present_only_for_rct():
    rct = _system_for("rct")
    assert "RANDOMIZED" in rct.upper() or "RCT" in rct
    assert '"rct"' in rct                    # the rct JSON object spec
    assert "allocation_concealment" in rct
    assert "arms" in rct
    # not present in a non-rct tier
    assert "allocation_concealment" not in _system_for("case_report")


def test_transparency_and_is_primary_in_base_tail_all_tiers():
    for st in ("primary", "synthesis", "rct", "case_report"):
        s = _system_for(st)
        assert "transparency" in s            # cross-cutting, always offered
        assert "is_primary" in s              # outcome flag, always offered
