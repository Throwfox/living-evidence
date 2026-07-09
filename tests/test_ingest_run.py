from pathlib import Path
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
_DOI_TEXT = f"intro {_DOI} methods"
_TITLE = "GLP-1 Receptor Agonist Hepatocellular Carcinoma Outcomes"


def test_matches_by_doi_writes_txt_and_moves_pdf(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": _DOI, "pmid": "1234567"}, _TITLE)])
    _drop(st, "a.pdf")
    res = run_ingest(st, pdf_to_text=_fake({"a.pdf": _DOI_TEXT}))
    assert res["matched"] == [{"pdf": "a.pdf", "study_id": "s_1", "method": "doi", "score": 1.0}]
    assert (st / "fulltext" / "s_1.txt").read_text(encoding="utf-8") == _DOI_TEXT
    assert (st / "fulltext" / "ingest" / "processed" / "s_1.pdf").exists()
    assert not (st / "fulltext" / "ingest" / "a.pdf").exists()


def test_unmatched_leaves_pdf_in_ingest(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": _DOI}, _TITLE)])
    _drop(st, "b.pdf")
    res = run_ingest(st, pdf_to_text=_fake({"b.pdf": "no identifiers and no title overlap here"}))
    assert res["unmatched"] == ["b.pdf"]
    assert (st / "fulltext" / "ingest" / "b.pdf").exists()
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
