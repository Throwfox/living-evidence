from living_evidence.tools.schema.models import Study, VenueType
from living_evidence.tools.sources.fulltext_identity import (
    check_identity, jats_metadata, text_metadata,
)


def _study(**identifiers):
    return Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                 identifiers=identifiers, title="GLP-1 and colorectal cancer")


def test_exact_pmid_jats_is_verified():
    raw = (b'<article><front><article-meta>'
           b'<article-id pub-id-type="pmid">40000001</article-id>'
           b'<article-title>GLP-1 and colorectal cancer</article-title>'
           b'</article-meta></front><body><p>Results.</p></body></article>')
    result = check_identity(_study(pmid="40000001"), jats_metadata(raw))
    assert result["extraction_allowed"] is True
    assert result["exact_identifier_matches"] == ["pmid"]


def test_conflicting_doi_rejects_even_when_pmid_matches():
    raw = (b'<article><front><article-meta>'
           b'<article-id pub-id-type="pmid">40000001</article-id>'
           b'<article-id pub-id-type="doi">10.9999/wrong</article-id>'
           b'<article-title>GLP-1 and colorectal cancer</article-title>'
           b'</article-meta></front><body><p>Results.</p></body></article>')
    result = check_identity(_study(pmid="40000001", doi="10.1234/right"),
                            jats_metadata(raw))
    assert result["disposition"] == "identity_mismatch"
    assert result["extraction_allowed"] is False and result["conflicts"] == ["doi"]


def test_correct_and_conflicting_values_together_are_rejected():
    raw = (b'<article><front><article-meta>'
           b'<article-id pub-id-type="pmid">40000001</article-id>'
           b'<article-id pub-id-type="pmid">99999999</article-id>'
           b'<article-id pub-id-type="doi">10.1234/right</article-id>'
           b'<article-id pub-id-type="doi">10.9999/wrong</article-id>'
           b'<article-title>GLP-1 and colorectal cancer</article-title>'
           b'</article-meta></front><body><p>Results.</p></body></article>')
    result = check_identity(_study(pmid="40000001", doi="10.1234/right"),
                            jats_metadata(raw))
    assert result["disposition"] == "identity_mismatch"
    assert result["conflicts"] == ["doi", "pmid"]


def test_title_only_never_authorizes_automated_candidate():
    raw = (b'<article><front><article-meta>'
           b'<article-title>GLP-1 and colorectal cancer</article-title>'
           b'</article-meta></front><body><p>Results.</p></body></article>')
    result = check_identity(_study(pmid="40000001"), jats_metadata(raw))
    assert result["title_similarity"] == 1.0
    assert result["disposition"] == "identity_ambiguous"
    assert result["extraction_allowed"] is False


def test_invalid_xml_is_not_extractable():
    result = check_identity(_study(pmid="40000001"), jats_metadata(b"<bad"))
    assert result["disposition"] == "invalid_fulltext"
    assert result["extraction_allowed"] is False


def test_pdf_reference_doi_on_later_page_cannot_authorize_candidate():
    metadata = text_metadata(
        "Wrong paper DOI: 10.9999/wrong\fReferences cite 10.1234/right")
    result = check_identity(_study(doi="10.1234/right"), metadata)
    assert result["disposition"] == "identity_mismatch"
    assert result["extraction_allowed"] is False


def test_exact_pdf_doi_with_wrong_first_page_title_is_rejected():
    metadata = text_metadata(
        "Unrelated surgical case report DOI: 10.1234/right",
        title="GLP-1 and colorectal cancer")
    result = check_identity(_study(doi="10.1234/right"), metadata)
    assert result["disposition"] == "identity_mismatch"
    assert "title_header" in result["conflicts"]


def test_exact_pdf_doi_allows_additional_unstructured_header_identifier():
    metadata = text_metadata(
        "GLP-1 and colorectal cancer DOI: 10.1234/right Journal DOI: 10.1234",
        title="GLP-1 and colorectal cancer")
    result = check_identity(_study(doi="10.1234/right"), metadata)
    assert result["disposition"] == "identity_verified"
    assert result["extraction_allowed"] is True
    assert result["exact_identifier_matches"] == ["doi"]
    assert result["conflicts"] == []
