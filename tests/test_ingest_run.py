from pathlib import Path
import json
from living_evidence.tools.schema.models import Study, VenueType
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.ingest.pdf import IngestError
from living_evidence.tools.ingest.run import run_ingest


def _store(tmp_path, studies):
    st = tmp_path / "store"
    (st / "studies").mkdir(parents=True)
    (st / "fulltext" / "ingest").mkdir(parents=True)
    for sid, ident, title in studies:
        write_node(Study(study_id=sid, venue_type=VenueType.peer_reviewed_journal,
                         identifiers=ident, title=title),
                   st / "studies" / f"{sid}.json")
    return st


def _drop(st, name):
    p = st / "fulltext" / "ingest" / name
    p.write_bytes(b"%PDF-1.4 fake")
    return p


def _fake(mapping):
    def f(path):
        return mapping[Path(path).name]
    return f


_DOI = "10.1234/test.0001"
_TITLE = "GLP-1 Receptor Agonist Hepatocellular Carcinoma Outcomes"
_DOI_TEXT = f"{_TITLE}\nDOI: {_DOI}\nintro methods"


def test_matches_by_doi_registers_immutable_text_and_moves_pdf(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": _DOI, "pmid": "1234567"}, _TITLE)])
    _drop(st, "a.pdf")
    res = run_ingest(st, pdf_to_text=_fake({"a.pdf": _DOI_TEXT}))
    assert res["matched"] == [{"pdf": "a.pdf", "study_id": "s_1", "method": "doi", "score": 1.0}]
    index = json.loads((st / "fulltext" / "index.json").read_text())
    active = st / "fulltext" / index["s_1"]["active_path"]
    assert active.read_text(encoding="utf-8") == _DOI_TEXT
    assert index["s_1"]["source"] == "manual_pdf_ingest"
    assert len(index["s_1"]["source_sha256"]) == 64
    assert index["s_1"]["extraction_pending"] is True
    assert not (st / "fulltext" / "s_1.txt").exists()
    assert (st / "fulltext" / "ingest" / "processed" / "s_1.pdf").exists()
    assert not (st / "fulltext" / "ingest" / "a.pdf").exists()


def test_unmatched_leaves_pdf_in_ingest(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "b.pdf")
    res = run_ingest(st, pdf_to_text=_fake({"b.pdf": "no identifiers and no title overlap here"}))
    assert res["unmatched"] == ["b.pdf"]
    assert (st / "fulltext" / "ingest" / "b.pdf").exists()
    assert not (st / "fulltext" / "s_1.txt").exists()


def test_title_only_match_requires_confirmation_and_is_not_promoted(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "title-only.pdf")
    result = run_ingest(st, pdf_to_text=_fake({"title-only.pdf": _TITLE}))
    assert result["matched"] == []
    assert result["ambiguous"] == [{
        "pdf": "title-only.pdf", "candidates": ["s_1"],
        "reason": "title_only_requires_confirmation", "score": 1.0,
    }]
    assert (st / "fulltext" / "ingest" / "title-only.pdf").exists()
    assert not (st / "fulltext" / "s_1.txt").exists()


def test_ingesterror_isolated_batch_continues(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "bad.pdf")
    _drop(st, "good.pdf")
    def fake(path):
        name = Path(path).name
        if name == "bad.pdf":
            raise IngestError("corrupt")
        return f"see {_DOI}"
    res = run_ingest(st, pdf_to_text=fake)
    assert res["errors"] == [{"pdf": "bad.pdf", "error": "corrupt"}]
    assert [m["pdf"] for m in res["matched"]] == ["good.pdf"]


def test_duplicate_match_is_ambiguous(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "first.pdf")
    _drop(st, "second.pdf")
    res = run_ingest(st, pdf_to_text=_fake({"first.pdf": _DOI, "second.pdf": _DOI}))
    assert [m["pdf"] for m in res["matched"]] == ["first.pdf"]
    assert res["ambiguous"] and res["ambiguous"][0]["pdf"] == "second.pdf"


def test_existing_manual_fulltext_is_never_overwritten(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    existing = st / "fulltext" / "s_1.txt"
    existing.write_text("ORIGINAL")
    _drop(st, "replacement.pdf")
    result = run_ingest(
        st, pdf_to_text=_fake({"replacement.pdf": f"{_TITLE} DOI: {_DOI}"}))
    assert existing.read_text() == "ORIGINAL"
    assert result["matched"] == []
    assert result["ambiguous"][0]["reason"] == "existing_fulltext_requires_resolution"
    assert (st / "fulltext" / "ingest" / "replacement.pdf").exists()


def test_existing_non_txt_fulltext_is_never_superseded(tmp_path):
    for suffix in (".xml", ".md", ".pdf"):
        st = _store(tmp_path / suffix[1:], [("s_1", {"doi": _DOI}, _TITLE)])
        existing = st / "fulltext" / f"s_1{suffix}"
        existing.write_bytes(b"ORIGINAL")
        pending = _drop(st, f"replacement-{suffix[1:]}.pdf")

        result = run_ingest(
            st, pdf_to_text=_fake({pending.name: _DOI_TEXT}))

        assert result["matched"] == []
        assert result["ambiguous"][0]["reason"] == "existing_fulltext_requires_resolution"
        assert existing.read_bytes() == b"ORIGINAL" and pending.exists()
        assert not (st / "fulltext" / "index.json").exists()


def test_uppercase_pdf_extension_is_ingested(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "ARTICLE.PDF")

    result = run_ingest(
        st, pdf_to_text=_fake({"ARTICLE.PDF": _DOI_TEXT}))

    assert result["matched"][0]["pdf"] == "ARTICLE.PDF"
    assert (st / "fulltext" / "ingest" / "processed" / "s_1.pdf").exists()


def test_empty_text_is_error(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "empty.pdf")
    res = run_ingest(st, pdf_to_text=_fake({"empty.pdf": "   "}))
    assert res["errors"] == [{"pdf": "empty.pdf", "error": "empty-text"}]


def test_dry_run_writes_nothing(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "a.pdf")
    res = run_ingest(st, pdf_to_text=_fake({"a.pdf": _DOI}), dry_run=True)
    assert res["matched"][0]["study_id"] == "s_1"
    assert not (st / "fulltext" / "s_1.txt").exists()
    assert (st / "fulltext" / "ingest" / "a.pdf").exists()


def test_no_ingest_dir_returns_note(tmp_path):
    st = tmp_path / "store"
    (st / "studies").mkdir(parents=True)
    res = run_ingest(st)
    assert res["matched"] == [] and "note" in res


def test_corrupt_fulltext_index_blocks_ingest_without_overwriting_it(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    original = b"{broken"
    (st / "fulltext" / "index.json").write_bytes(original)
    pending = _drop(st, "a.pdf")

    result = run_ingest(st, pdf_to_text=_fake({"a.pdf": _DOI_TEXT}))

    assert result["matched"] == []
    assert result["errors"][0]["pdf"] is None
    assert (st / "fulltext" / "index.json").read_bytes() == original
    assert pending.exists()


def test_ingested_text_is_rechecked_as_automated_before_extraction(tmp_path):
    from living_evidence.tools.pipeline.extract_run import resolve_fulltext
    from living_evidence.tools.schema.mdio import read_node

    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "wrong-title.pdf")
    wrong = f"Unrelated surgical case report\nDOI: {_DOI}\nResults"
    result = run_ingest(st, pdf_to_text=_fake({"wrong-title.pdf": wrong}))
    assert result["matched"][0]["study_id"] == "s_1"

    study = read_node(st / "studies" / "s_1.json")
    resolution = resolve_fulltext(
        study, st / "fulltext", fetch=None, api_key=None)
    assert resolution.text is None
    assert resolution.disposition == "identity_mismatch"
    assert resolution.attempts[0]["automated"] is True
    assert "title_header" in resolution.attempts[0]["conflicts"]


def test_tampered_original_uploaded_pdf_invalidates_derived_active_text(tmp_path):
    from living_evidence.tools.pipeline.extract_run import resolve_fulltext
    from living_evidence.tools.schema.mdio import read_node

    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "article.pdf")
    run_ingest(st, pdf_to_text=_fake({"article.pdf": _DOI_TEXT}))
    (st / "fulltext" / "ingest" / "processed" / "s_1.pdf").write_bytes(
        b"tampered")

    study = read_node(st / "studies" / "s_1.json")
    resolution = resolve_fulltext(
        study, st / "fulltext", fetch=None, api_key=None)

    assert resolution.text is None
    assert resolution.disposition == "invalid_fulltext"
    assert resolution.attempts[0]["error"] == "source_content_hash_mismatch"
