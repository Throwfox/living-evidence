from living_evidence.tools.sources.venue import classify_venue


def test_biorxiv_doi_is_preprint():
    assert classify_venue("10.1101/2023.01.01.123456") == "preprint"


def test_medrxiv_style_64898_doi_is_preprint():
    assert classify_venue("10.64898/2026.05.26.26353962") == "preprint"


def test_case_insensitive_prefix():
    assert classify_venue("10.1101/ABC") == "preprint"


def test_journal_doi_keeps_default():
    assert classify_venue("10.2337/dc24-0001") == "peer-reviewed-journal"


def test_none_doi_keeps_default():
    assert classify_venue(None) == "peer-reviewed-journal"


def test_explicit_default_respected():
    assert classify_venue(None, default="trial-registry") == "trial-registry"
