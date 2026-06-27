import pytest
from living_evidence.tools.ingest.pdf import pdf_to_text, IngestError


def test_pdf_to_text_roundtrip(tmp_path):
    fitz = pytest.importorskip("fitz")
    p = tmp_path / "x.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Hello world DOI 10.1234/abc.def")
    doc.save(str(p))
    doc.close()
    text = pdf_to_text(p)
    assert "Hello world" in text and "10.1234/abc.def" in text


def test_pdf_to_text_raises_on_bad_path(tmp_path):
    pytest.importorskip("fitz")
    with pytest.raises(IngestError):
        pdf_to_text(tmp_path / "does-not-exist.pdf")


@pytest.mark.smoke
def test_pdf_to_text_on_real_store_pdf():
    import glob
    pytest.importorskip("fitz")
    pdfs = glob.glob("stores/glp1-cancer/fulltext/ingest/*.pdf")
    if not pdfs:
        pytest.skip("no real PDF in stores/glp1-cancer/fulltext/ingest/")
    text = pdf_to_text(pdfs[0])
    assert text.strip()
