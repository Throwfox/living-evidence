from living_evidence.tools.sources.design import classify_study


def test_rct_publication_type():
    assert classify_study(["Randomized Controlled Trial"], "X") == ("interventional", "rct", "C15417")


def test_meta_analysis_and_systematic_review():
    assert classify_study(["Meta-Analysis"], "X") == ("synthesis", "meta_analysis", "C17886")
    assert classify_study(["Systematic Review"], "X") == ("synthesis", "systematic_review", None)


def test_bare_review_is_narrative():
    assert classify_study(["Review"], "A mechanistic overview") == ("synthesis", "narrative_review", "C42729")


def test_case_report_publication_type():
    assert classify_study(["Case Reports", "Journal Article"], "X") == ("observational", "case_report", "C15362")


def test_editorial_family_is_non_research():
    for pt in ("Editorial", "Comment", "Letter", "News"):
        assert classify_study([pt], "X") == ("non_research", None, "C223335")


def test_bare_journal_article_returns_none():
    # PubMed under-tags recent papers; the generic type resolves to nothing.
    assert classify_study(["Journal Article"], "A cohort study of GLP-1 and cancer") is None


def test_title_backstops():
    assert classify_study([], "A systematic review and meta-analysis")[:2] == ("synthesis", "meta_analysis")
    assert classify_study([], "GLP-1 in cancer: a case report")[:2] == ("observational", "case_report")
    assert classify_study([], "A randomized controlled trial of semaglutide")[:2] == ("interventional", "rct")


def test_target_trial_emulation_not_rct():
    # TTE is observational; the RCT title backstop must not claim it.
    assert classify_study([], "Target trial emulation of GLP-1 and cancer risk") is None
