from living_evidence.tools.sources.design import classify_design_tier, RCT, SYNTHESIS, PRIMARY, CASE_REPORT


def test_rct_from_pubtype():
    assert classify_design_tier(["Randomized Controlled Trial", "Journal Article"], "A drug trial") == RCT
    assert classify_design_tier(["Clinical Trial, Phase III"], "Phase 3 study") == RCT
    assert classify_design_tier(["Pragmatic Clinical Trial"], "Pragmatic trial") == RCT


def test_rct_from_title_when_untagged():
    assert classify_design_tier(["Journal Article"], "A randomized controlled trial of semaglutide") == RCT
    assert classify_design_tier([], "Liraglutide vs placebo: a placebo-controlled trial") == RCT


def test_meta_analysis_of_rcts_stays_synthesis():
    # synthesis is detected before rct: an SR/MA of trials is not an rct
    assert classify_design_tier(["Meta-Analysis"], "Systematic review and meta-analysis of GLP-1 RA trials") == SYNTHESIS


def test_observational_stays_primary():
    assert classify_design_tier(["Journal Article"], "Cohort study of GLP-1 RA users in a claims database") == PRIMARY
    assert classify_design_tier(["Observational Study"], "Retrospective cohort") == PRIMARY


def test_case_report_unchanged():
    assert classify_design_tier(["Case Reports"], "A case of thyroid cancer") == CASE_REPORT


def test_target_trial_emulation_title_stays_primary():
    """TTE signals in title must not trigger rct classification (they are observational)."""
    assert classify_design_tier(["Journal Article"], "Emulating a randomized trial of semaglutide using real-world data") == PRIMARY
    assert classify_design_tier([], "Target trial emulation of GLP-1 RA and cancer risk") == PRIMARY


def test_pubtype_rct_overrides_emulation_title():
    """Regression: if PubType says RCT, it's an RCT even if title mentions emulation."""
    assert classify_design_tier(["Randomized Controlled Trial"], "Target trial emulation of randomized trial methods") == RCT
