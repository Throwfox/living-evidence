from pathlib import Path
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry, discover_vocab_root


def _seed(tmp_path: Path):
    (tmp_path / "outcomes.json").write_text(
        '[{"code":"MACE","label":"Major adverse cardiovascular events",'
        '"synonyms":["major adverse cardiac events","MACE"],'
        '"broader":["ctcae-cardiac-ge2"],"status":"validated"},'
        '{"code":"ctcae-cardiac-ge2","label":"Grade \\u22652 cardiac events (CTCAE)",'
        '"synonyms":["grade 2 or greater cardiac event"],"status":"validated"}]',
        encoding="utf-8")


def test_match_by_label_and_synonym(tmp_path):
    _seed(tmp_path)
    v = Vocab.load("outcomes", root=tmp_path)
    assert v.match("MACE").code == "MACE"
    assert v.match("Major Adverse Cardiac Events").code == "MACE"   # synonym, case-insensitive
    assert v.match("grade 2 or greater cardiac event").code == "ctcae-cardiac-ge2"
    assert v.match("pancreatic cancer incidence") is None
    assert v.codes() == {"MACE", "ctcae-cardiac-ge2"}
    assert v.entries["MACE"].broader == ["ctcae-cardiac-ge2"]


def test_add_provisional_and_save(tmp_path):
    _seed(tmp_path)
    v = Vocab.load("outcomes", root=tmp_path)
    v.add_provisional(VocabEntry(code="crc-incidence", label="Colorectal cancer incidence"))
    v.save()
    reloaded = Vocab.load("outcomes", root=tmp_path)
    assert "crc-incidence" in reloaded.codes()
    assert reloaded.entries["crc-incidence"].status == "provisional"


def test_discover_vocab_root_uses_explicit_environment(tmp_path, monkeypatch):
    root = tmp_path / "shared-vocab"
    root.mkdir()
    (root / "outcomes.json").write_text("[]", encoding="utf-8")
    monkeypatch.setenv("LIVING_EVIDENCE_VOCAB_ROOT", str(root))

    assert discover_vocab_root() == root.resolve()


def test_discover_vocab_root_skips_inaccessible_candidate(tmp_path, monkeypatch):
    blocked = tmp_path / "blocked-vocab"
    monkeypatch.setenv("LIVING_EVIDENCE_VOCAB_ROOT", str(blocked))
    real_is_file = Path.is_file

    def permission_checked(path):
        if path.parent == blocked:
            raise PermissionError("candidate is outside the service account boundary")
        return real_is_file(path)

    monkeypatch.setattr(Path, "is_file", permission_checked)

    assert discover_vocab_root() != blocked
