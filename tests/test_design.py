from living_evidence.tools.sources.design import (
    classify_design_tier, PRIMARY, SYNTHESIS, CASE_REPORT,
    NARRATIVE_REVIEW, EDITORIAL, DEFAULT_EXCLUDED_TIERS,
)


def test_plain_article_is_primary():
    assert classify_design_tier(["Journal Article"], "A cohort study") == PRIMARY


def test_case_report():
    assert classify_design_tier(["Case Reports", "Journal Article"], "x") == CASE_REPORT


def test_narrative_review():
    assert classify_design_tier(["Journal Article", "Review"], "GLP-1 and cancer") == NARRATIVE_REVIEW


def test_systematic_review_by_pubtype():
    assert classify_design_tier(["Systematic Review"], "x") == SYNTHESIS
    assert classify_design_tier(["Meta-Analysis"], "x") == SYNTHESIS


def test_systematic_review_by_title_when_pubmed_only_tagged_review():
    # Real 2026 case: PubMed tagged only "Review" but the title says meta-analysis.
    t = "Incretin-Based Therapy and Thyroid Cancer Risk: A Systematic Review and Meta-Analysis"
    assert classify_design_tier(["Journal Article", "Review"], t) == SYNTHESIS


def test_editorial_and_comment():
    assert classify_design_tier(["Editorial"], "x") == EDITORIAL
    assert classify_design_tier(["Comment"], "x") == EDITORIAL


def test_default_excluded_tiers():
    # DEFAULT_EXCLUDED_TIERS uses class/design names (not legacy tier tokens).
    # "narrative_review" is a study_design subtype; "non_research" is the study_class
    # for editorial/comment/letter/news (replaces the old "editorial" tier token).
    assert NARRATIVE_REVIEW in DEFAULT_EXCLUDED_TIERS
    assert "non_research" in DEFAULT_EXCLUDED_TIERS
    assert EDITORIAL not in DEFAULT_EXCLUDED_TIERS  # old tier token replaced by class name
    assert SYNTHESIS not in DEFAULT_EXCLUDED_TIERS
    assert CASE_REPORT not in DEFAULT_EXCLUDED_TIERS


def test_case_report_by_title_when_pubmed_only_tagged_article():
    # Real 2026 case: PubMed tagged only "Journal Article" but the title says case.
    t = "Glycaemic changes during early semaglutide treatment: a case of pancreatic adenocarcinoma"
    assert classify_design_tier(["Journal Article"], t) == CASE_REPORT
    assert classify_design_tier([], "GLP-1 RA: a case report") == CASE_REPORT
    assert classify_design_tier([], "A case series of thyroid tumors") == CASE_REPORT
