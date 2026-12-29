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


# ---- what a person decides about a PDF that waits ----

def _readable(st, study_id="s_1"):
    from living_evidence.tools.pipeline.extract_run import local_fulltext_path, resolve_fulltext
    from living_evidence.tools.schema.mdio import read_node
    study = read_node(st / "studies" / f"{study_id}.json")
    found = resolve_fulltext(study, st / "fulltext", fetch=None, api_key=None, look_online=False)
    assert (found.text is not None) == (local_fulltext_path(st / "fulltext", study_id, study=study) is not None)
    return found


def test_a_title_only_pdf_is_filed_when_a_person_confirms_it_and_extract_reads_it(tmp_path):
    from living_evidence.tools.ingest.run import file_pdf
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "scan.pdf")
    read = _fake({"scan.pdf": f"{_TITLE}\nMethods and results"})
    filed = file_pdf(st, "scan.pdf", "s_1", pdf_to_text=read)
    assert filed == {"pdf": "scan.pdf", "study_id": "s_1", "method": "title", "score": 1.0}
    entry = json.loads((st / "fulltext" / "index.json").read_text())["s_1"]
    assert entry["identity_match"] == {"method": "title", "score": 1.0, "confirmed": True}
    assert entry["source_filename"] == "scan.pdf" and entry["extraction_pending"] is True
    assert (st / "fulltext" / "ingest" / "processed" / "s_1.pdf").exists()
    found = _readable(st)
    assert found.disposition == "local_user_attested" and "Methods and results" in found.text


def test_a_title_only_match_says_when_the_pdf_prints_another_doi(tmp_path):
    """A published comment prints the paper's title and its own DOI."""
    from living_evidence.tools.ingest.run import file_pdf
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "comment.pdf")
    read = _fake({"comment.pdf": f"Comment on\n{_TITLE}\nhttps://doi.org/10.1234/other.9"})
    row = run_ingest(st, pdf_to_text=read)["ambiguous"][0]
    assert row["other_dois"] == ["10.1234/other.9"] and row["candidates"] == ["s_1"]
    file_pdf(st, "comment.pdf", "s_1", pdf_to_text=read)               # the person saw that, and confirmed
    assert _readable(st).disposition == "local_user_attested"


def test_a_file_nobody_confirmed_is_still_refused_by_its_identifiers(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "a.pdf")
    run_ingest(st, pdf_to_text=_fake({"a.pdf": _DOI_TEXT}))
    index = st / "fulltext" / "index.json"
    entry = json.loads(index.read_text())
    assert "confirmed" not in entry["s_1"]["identity_match"]
    text = st / "fulltext" / entry["s_1"]["active_path"]
    text.write_text(f"{_TITLE}\nhttps://doi.org/10.1234/other.9")
    import hashlib
    entry["s_1"]["sha256"] = hashlib.sha256(text.read_bytes()).hexdigest()
    index.write_text(json.dumps(entry))
    assert _readable(st).disposition == "identity_mismatch"


def test_a_person_can_file_a_pdf_that_matches_nothing(tmp_path):
    from living_evidence.tools.ingest.run import file_pdf
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "scan.pdf")
    filed = file_pdf(st, "scan.pdf", "s_1", pdf_to_text=_fake({"scan.pdf": "Poorly recognised text"}))
    assert filed["method"] == "person" and _readable(st).text == "Poorly recognised text"


def test_what_cannot_be_filed_is_refused_and_stays(tmp_path):
    import pytest
    from living_evidence.tools.ingest.run import NotFiled, file_pdf
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE), ("s_2", {"doi": "10.1234/two"}, "Another study of something else")])
    for name in ("a.pdf", "b.pdf", "empty.pdf"):
        _drop(st, name)
    read = _fake({"a.pdf": _DOI_TEXT, "b.pdf": _TITLE, "empty.pdf": " "})
    file_pdf(st, "a.pdf", "s_1", pdf_to_text=read)
    for name, study, why in (("b.pdf", "s_1", "already has full text"), ("empty.pdf", "s_2", "no text"),
                             ("gone.pdf", "s_2", "no longer waiting"), ("../../state.json", "s_2", "no longer waiting"),
                             ("b.pdf", "s_7", "not in this project")):
        with pytest.raises(NotFiled, match=why):
            file_pdf(st, name, study, pdf_to_text=read)
    assert {p.name for p in (st / "fulltext" / "ingest").glob("*.pdf")} == {"b.pdf", "empty.pdf"}


def test_a_title_only_match_to_a_study_with_full_text_has_nothing_to_confirm(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "a.pdf")
    _drop(st, "b.pdf")
    result = run_ingest(st, pdf_to_text=_fake({"a.pdf": _DOI_TEXT, "b.pdf": _TITLE}))
    assert result["ambiguous"][0]["reason"] in ("duplicate", "existing_fulltext_requires_resolution")
    result = run_ingest(st, pdf_to_text=_fake({"b.pdf": _TITLE}))
    assert result["ambiguous"][0]["reason"] == "existing_fulltext_requires_resolution"


def test_a_pdf_replaces_an_upload_that_can_no_longer_be_read(tmp_path):
    """The study is listed as missing, so "already has full text" would be wrong. The old PDF is kept."""
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "a.pdf")
    run_ingest(st, pdf_to_text=_fake({"a.pdf": _DOI_TEXT}))
    processed = st / "fulltext" / "ingest" / "processed"
    (processed / "s_1.pdf").write_bytes(b"changed afterwards")
    assert _readable(st).text is None
    (st / "fulltext" / "ingest" / "again.pdf").write_bytes(b"%PDF-1.4 again")
    result = run_ingest(st, pdf_to_text=_fake({"again.pdf": _DOI_TEXT + " again"}))
    assert [m["pdf"] for m in result["matched"]] == ["again.pdf"] and _readable(st).text.endswith("again")
    assert (processed / "s_1.pdf").read_bytes() == b"%PDF-1.4 again"
    assert [p.read_bytes() for p in processed.glob("s_1.replaced-*.pdf")] == [b"changed afterwards"]


def test_added_pdfs_are_kept_once_and_other_files_are_not_kept(tmp_path):
    from living_evidence.tools.ingest.run import add_pdf, remove_pdf
    st = tmp_path / "store"
    (st / "studies").mkdir(parents=True)
    assert add_pdf(st, "a.pdf", b"%PDF-1.4 one") == "a.pdf"
    assert add_pdf(st, "a.pdf", b"%PDF-1.4 two") == "a-1.pdf"          # another file with the same name
    assert add_pdf(st, "copy.pdf", b"%PDF-1.4 one") == "a.pdf"         # the same file again
    assert add_pdf(st, "download", b"\n%PDF-1.4 three") == "download.pdf"
    assert add_pdf(st, "../../x/evil.pdf", b"%PDF-1.4 four") == "evil.pdf"
    assert add_pdf(st, "login.pdf", b"<html>Sign in</html>") is None
    ingest = st / "fulltext" / "ingest"
    assert {p.name for p in ingest.iterdir()} == {"a.pdf", "a-1.pdf", "download.pdf", "evil.pdf"}
    assert remove_pdf(st, "a.pdf") and not remove_pdf(st, "a.pdf")
    (st / "state.json").write_text("{}")
    assert not remove_pdf(st, "../../state.json") and (st / "state.json").exists()


def test_filing_reports_its_progress(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "a.pdf")
    _drop(st, "b.pdf")
    seen = []
    run_ingest(st, pdf_to_text=_fake({"a.pdf": _DOI_TEXT, "b.pdf": "x"}), on_progress=seen.append)
    assert [(e["i"], e["n"], e["detail"]) for e in seen] == [(1, 2, "a.pdf"), (2, 2, "b.pdf")]
