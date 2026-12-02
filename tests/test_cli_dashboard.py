import json
from pathlib import Path
from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.models import Study, VenueType
from living_evidence.tools.schema.mdio import write_node


def test_dashboard_cli_writes_file(tmp_path, capsys):
    store = tmp_path / "s"
    for d in ("studies", "claims", "canonical_question"):
        (store / d).mkdir(parents=True)
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal, title="T"),
               store / "studies" / "s_1.json")
    rc = main(["dashboard", "--store", str(store)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    # A store with no synthesis keeps the older tabs; the distance tab is hidden
    # in this release (the fidelity tab went in 8a386a3, 2026-11-02).
    assert out["tabs"] == ["overview", "comparisons", "questions"]
    assert Path(out["path"]).exists()
    assert Path(out["path"]).name == "dashboard.html"
