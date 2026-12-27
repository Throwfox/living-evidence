"""Removing ontology IDs that were checked and found to name something else."""
import json
from pathlib import Path

import pytest

from living_evidence.tools.normalize.crosswalk_corrections import apply_crosswalk_corrections
from living_evidence.tools.normalize.governance import DIMENSIONS, vocabulary_identity
from living_evidence.tools.normalize.vocab import MANIFEST_FILE, Vocab
from living_evidence.tools.schema.cli import main

REPO = Path(__file__).resolve().parents[1]
CHECK_FILE = REPO / "docs" / "reports" / "old-vocabulary-ontology-id-check-20261201.json"
NOW = "2026-12-01T23:30:00+00:00"

TIRZEPATIDE = {"code": "tirzepatide", "label": "Tirzepatide", "status": "validated",
               "crosswalk": {"RXNORM": "2601723", "ATC": "C02AC"}}
NON_USER = {"code": "non-user", "label": "Non-user", "status": "validated",
            "crosswalk": {"ATC": "N06AA"}}
THYROID = {"code": "thyroid-cancer-incidence", "label": "Thyroid cancer incidence",
           "status": "validated", "crosswalk": {"MEDDRA": "10066474", "SNOMEDCT": "39118009"}}


def _dump(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _released_root(tmp_path: Path) -> Path:
    """A vocabulary whose active release differs from the older copies beside the manifest."""
    root = tmp_path / "vocab"
    release = ".releases/vocab-2026-10-26-test"
    _dump(root / release / "interventions.json", [TIRZEPATIDE])
    _dump(root / release / "comparators.json", [NON_USER])
    _dump(root / release / "outcomes.json", [THYROID])
    # Older copies: the wrong tirzepatide class is there too, the thyroid entry is not.
    _dump(root / "interventions.json", [TIRZEPATIDE])
    _dump(root / "comparators.json", [{**NON_USER, "crosswalk": {}}])
    identity = vocabulary_identity(root / release, DIMENSIONS)
    _dump(root / MANIFEST_FILE, {
        "schema_version": 1, "version": "vocab-2026-10-26-test",
        "fingerprint": identity["fingerprint"], "release_dir": release,
        "dimensions": list(DIMENSIONS), "review_outcomes": [{"proposal_id": "p1"}],
    })
    return root


def _row(dimension, code, system, id_, verdict="clear", names="something else"):
    return {"dimension": dimension, "code": code, "system": system, "id": id_,
            "id_names": names, "verdict": verdict}


def _package(root: Path, rows) -> dict:
    return {"correction_id": "idcheck-test",
            "base_vocabulary": vocabulary_identity(root, DIMENSIONS), "rows": rows}


def _tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


ROWS = [
    _row("interventions", "tirzepatide", "ATC", "C02AC", names="Imidazoline receptor agonists"),
    _row("interventions", "tirzepatide", "RXNORM", "2601723", verdict="keep", names="tirzepatide"),
    _row("comparators", "non-user", "ATC", "N06AA"),
    _row("outcomes", "thyroid-cancer-incidence", "SNOMEDCT", "39118009"),
    _row("outcomes", "thyroid-cancer-incidence", "MEDDRA", "10066474", verdict="not_checked"),
]


def test_preview_counts_the_removals_and_writes_nothing(tmp_path):
    root = _released_root(tmp_path)
    before = _tree(root)

    result = apply_crosswalk_corrections(_package(root, ROWS), vocab_root=root)

    assert result["applied"] is False
    assert result["cleared"] == 3
    assert result["entries_changed"] == 3
    assert result["by_dimension"] == {"interventions": 1, "comparators": 1, "outcomes": 1}
    assert result["older_copies_cleared"] == 1
    assert _tree(root) == before


def test_apply_publishes_a_new_release_without_the_cleared_ids(tmp_path):
    root = _released_root(tmp_path)
    parent = vocabulary_identity(root, DIMENSIONS)
    old_release = _tree(root / ".releases" / "vocab-2026-10-26-test")

    result = apply_crosswalk_corrections(_package(root, ROWS), vocab_root=root,
                                         apply=True, now=NOW)

    assert result["applied"] is True
    assert Vocab.load("interventions", root=root).entries["tirzepatide"].crosswalk == {
        "RXNORM": "2601723"}
    assert Vocab.load("comparators", root=root).entries["non-user"].crosswalk == {}
    assert Vocab.load("outcomes", root=root).entries["thyroid-cancer-incidence"].crosswalk == {
        "MEDDRA": "10066474"}
    # The release that was active stays exactly as it was.
    assert _tree(root / ".releases" / "vocab-2026-10-26-test") == old_release

    manifest = json.loads((root / MANIFEST_FILE).read_text(encoding="utf-8"))
    current = vocabulary_identity(root, DIMENSIONS)
    assert current["version"] == manifest["version"] == result["version"]
    assert manifest["version"].startswith("vocab-2026-12-01-idcheck-")
    assert manifest["fingerprint"] == current["fingerprint"] != parent["fingerprint"]
    assert manifest["parent_version"] == "vocab-2026-10-26-test"
    assert manifest["parent_fingerprint"] == parent["fingerprint"]
    assert manifest["delta_id"] == "idcheck-test"
    assert manifest["review_outcomes"] == []
    assert manifest["crosswalk_corrections"] == [
        {"dimension": "comparators", "code": "non-user", "system": "ATC", "id": "N06AA",
         "id_names": "something else"},
        {"dimension": "interventions", "code": "tirzepatide", "system": "ATC", "id": "C02AC",
         "id_names": "Imidazoline receptor agonists"},
        {"dimension": "outcomes", "code": "thyroid-cancer-incidence", "system": "SNOMEDCT",
         "id": "39118009", "id_names": "something else"},
    ]
    assert (root / manifest["release_dir"] / "interventions.json").is_file()


def test_apply_keeps_the_manifest_it_replaces(tmp_path):
    root = _released_root(tmp_path)
    previous = (root / MANIFEST_FILE).read_bytes()

    apply_crosswalk_corrections(_package(root, ROWS), vocab_root=root, apply=True, now=NOW)

    kept = list((root / ".backups").glob("manifest-*.json"))
    assert len(kept) == 1 and kept[0].read_bytes() == previous


def test_apply_removes_the_same_ids_from_the_older_copies(tmp_path):
    root = _released_root(tmp_path)

    result = apply_crosswalk_corrections(_package(root, ROWS), vocab_root=root,
                                         apply=True, now=NOW)

    assert result["older_copies_cleared"] == 1
    older = json.loads((root / "interventions.json").read_text(encoding="utf-8"))
    assert older[0]["crosswalk"] == {"RXNORM": "2601723"}
    assert not (root / "outcomes.json").exists()        # never created where there was none


def test_a_changed_vocabulary_is_refused(tmp_path):
    root = _released_root(tmp_path)
    package = _package(root, ROWS)
    package["base_vocabulary"] = {"fingerprint": "0" * 64}
    before = _tree(root)

    with pytest.raises(ValueError, match="checked against a different vocabulary"):
        apply_crosswalk_corrections(package, vocab_root=root, apply=True, now=NOW)
    assert _tree(root) == before


def test_a_row_that_does_not_match_the_vocabulary_is_refused(tmp_path):
    root = _released_root(tmp_path)
    rows = [*ROWS, _row("interventions", "tirzepatide", "SNOMEDCT", "111"),
            _row("outcomes", "no-such-entry", "ATC", "A10BJ")]
    before = _tree(root)

    with pytest.raises(ValueError) as error:
        apply_crosswalk_corrections(_package(root, rows), vocab_root=root, apply=True, now=NOW)
    assert "interventions/tirzepatide SNOMEDCT 111" in str(error.value)
    assert "outcomes/no-such-entry ATC A10BJ" in str(error.value)
    assert _tree(root) == before


def test_nothing_to_clear_publishes_nothing(tmp_path):
    root = _released_root(tmp_path)
    before = _tree(root)

    result = apply_crosswalk_corrections(
        _package(root, [r for r in ROWS if r["verdict"] != "clear"]),
        vocab_root=root, apply=True, now=NOW)

    assert result["cleared"] == 0 and result["applied"] is False
    assert _tree(root) == before


def test_a_vocabulary_without_releases_gets_its_first_one(tmp_path):
    root = tmp_path / "vocab"
    _dump(root / "interventions.json", [TIRZEPATIDE])
    rows = [_row("interventions", "tirzepatide", "ATC", "C02AC")]

    result = apply_crosswalk_corrections(_package(root, rows), vocab_root=root,
                                         apply=True, now=NOW)

    assert result["applied"] is True
    assert Vocab.load("interventions", root=root).entries["tirzepatide"].crosswalk == {
        "RXNORM": "2601723"}
    assert json.loads((root / "interventions.json").read_text())[0]["crosswalk"] == {
        "RXNORM": "2601723"}
    assert not (root / ".backups").exists()


def test_cli_is_a_dry_run_unless_told_to_apply(tmp_path, capsys):
    root = _released_root(tmp_path)
    before = _tree(root)
    check = tmp_path / "check.json"
    check.write_text(json.dumps(_package(root, ROWS)), encoding="utf-8")

    assert main(["vocab", "clear-ids", str(check), "--vocab-root", str(root)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["applied"] is False and out["cleared"] == 3
    assert _tree(root) == before

    assert main(["vocab", "clear-ids", str(check), "--vocab-root", str(root), "--apply"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["applied"] is True
    assert Vocab.load("comparators", root=root).entries["non-user"].crosswalk == {}


def test_cli_reports_a_refused_file_without_a_traceback(tmp_path, capsys):
    root = _released_root(tmp_path)
    package = _package(root, ROWS)
    package["base_vocabulary"] = {"fingerprint": "0" * 64}
    check = tmp_path / "check.json"
    check.write_text(json.dumps(package), encoding="utf-8")

    assert main(["vocab", "clear-ids", str(check), "--vocab-root", str(root), "--apply"]) == 1
    assert "different vocabulary" in json.loads(capsys.readouterr().out)["error"]

    assert main(["vocab", "clear-ids", str(tmp_path / "missing.json"),
                 "--vocab-root", str(root)]) == 1
    assert "cannot read" in json.loads(capsys.readouterr().out)["error"]


# --- the vocabulary shipped in this repository ---------------------------------------------

def _checked_rows() -> list[dict]:
    return json.loads(CHECK_FILE.read_text(encoding="utf-8"))["rows"]


def test_the_check_covers_every_id_in_the_release_it_was_made_against():
    check = json.loads(CHECK_FILE.read_text(encoding="utf-8"))
    release = REPO / "vocab" / ".releases" / check["base_vocabulary"]["version"]
    in_release = {(dim, entry["code"], system, str(value))
                  for dim in DIMENSIONS
                  for entry in json.loads((release / f"{dim}.json").read_text(encoding="utf-8"))
                  for system, value in (entry.get("crosswalk") or {}).items() if value}
    checked = {(r["dimension"], r["code"], r["system"], r["id"]) for r in check["rows"]}

    assert checked == in_release
    assert {r["verdict"] for r in check["rows"]} == {"clear", "keep", "not_checked"}
    assert all(r["id_names"] for r in check["rows"] if r["verdict"] == "clear")


def test_the_shipped_vocabulary_has_none_of_the_ids_found_wrong():
    root = REPO / "vocab"
    wrong = [r for r in _checked_rows() if r["verdict"] == "clear"]
    assert len(wrong) == 81

    vocabs = {dim: Vocab.load(dim, root=root, read_only=True) for dim in DIMENSIONS}
    still_there = [f"{r['dimension']}/{r['code']} {r['system']} {r['id']}" for r in wrong
                   if vocabs[r["dimension"]].entries[r["code"]].crosswalk.get(r["system"]) == r["id"]]
    assert still_there == []

    older = {dim: {e["code"]: e for e in json.loads((root / f"{dim}.json").read_text("utf-8"))}
             for dim in DIMENSIONS}
    in_older_copies = [f"{r['dimension']}/{r['code']} {r['system']} {r['id']}" for r in wrong
                       if (older[r["dimension"]].get(r["code"], {}).get("crosswalk") or {})
                       .get(r["system"]) == r["id"]]
    assert in_older_copies == []


def test_the_shipped_vocabulary_keeps_the_ids_found_right():
    root = REPO / "vocab"
    vocabs = {dim: Vocab.load(dim, root=root, read_only=True) for dim in DIMENSIONS}
    for row in _checked_rows():
        if row["verdict"] == "clear":
            continue
        entry = vocabs[row["dimension"]].entries[row["code"]]
        assert entry.crosswalk.get(row["system"]) == row["id"], row


def test_the_shipped_manifest_matches_the_shipped_files():
    identity = vocabulary_identity(REPO / "vocab", DIMENSIONS)
    assert not identity["version"].startswith("snapshot-")
