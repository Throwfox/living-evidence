import json

import living_evidence.tools.schema.cli as cli
import living_evidence.tools.sources.pubmed as pm
import living_evidence.tools.sources.clinicaltrials as ct
import living_evidence.tools.pipeline.find_digest as fd
from living_evidence.tools.sources.design import SYNTHESIS


def _seed_store(tmp_path):
    # Seed a real ProjectState ledger (the find dispatch loads + validates it).
    from living_evidence.tools.state.ledger import new_state
    from living_evidence.tools.state.io import save_state
    store = tmp_path / "store"
    store.mkdir()
    save_state(new_state(str(store), now="2026-06-18T00:00:00+00:00", query="glp1"),
               str(store))
    return store


def _config(tmp_path, design_screen=None):
    cfg = {"citation_verify_cmd": ["true"]}
    if design_screen is not None:
        cfg["design_screen"] = design_screen
    p = tmp_path / "config.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return p


def test_focus_rwd_skips_trials_and_excludes_rct(tmp_path, monkeypatch):
    store = _seed_store(tmp_path)
    cfg = _config(tmp_path)
    captured = {}

    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [])

    def _ct(*a, **k):
        captured["ct_called"] = True
        return []
    monkeypatch.setattr(ct, "search_clinicaltrials", _ct)

    def _fake_digest(records, trials, *a, **k):
        captured["excluded_tiers"] = set(k.get("excluded_tiers") or set())
        captured["trials"] = trials
        return {"accepted": 0, "queued": 0, "rejected": 0, "total": 0, "trials": 0}
    monkeypatch.setattr(fd, "run_find_digest", _fake_digest)

    rc = cli.main(["find", "glp1", "--retmax", "5", "--store", str(store),
                   "--config", str(cfg), "--focus", "rwd"])

    assert rc == 0
    assert "interventional" in captured["excluded_tiers"] and SYNTHESIS in captured["excluded_tiers"]
    assert captured["trials"] == []                 # CT.gov skipped under rwd
    assert captured.get("ct_called") is not True


def test_focus_all_fetches_trials(tmp_path, monkeypatch):
    store = _seed_store(tmp_path)
    cfg = _config(tmp_path)
    captured = {}

    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [])
    monkeypatch.setattr(
        ct, "search_clinicaltrials",
        lambda *a, **k: (captured.__setitem__("ct_called", True) or []))
    monkeypatch.setattr(
        fd, "run_find_digest",
        lambda records, trials, *a, **k: {"accepted": 0, "queued": 0,
                                          "rejected": 0, "total": 0, "trials": 0})

    rc = cli.main(["find", "glp1", "--retmax", "5", "--store", str(store),
                   "--config", str(cfg), "--focus", "all"])
    assert rc == 0
    assert captured.get("ct_called") is True


def test_explicit_excluded_tiers_treated_as_all_and_fetches_trials(tmp_path, monkeypatch):
    # explicit design_screen.excluded_tiers wins and is treated as all-equivalent
    # for trials: CT.gov IS fetched even though config has no focus.
    store = _seed_store(tmp_path)
    cfg = _config(tmp_path, design_screen={"excluded_tiers": ["synthesis"]})
    captured = {}

    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [])
    monkeypatch.setattr(
        ct, "search_clinicaltrials",
        lambda *a, **k: (captured.__setitem__("ct_called", True) or []))

    def _fake_digest(records, trials, *a, **k):
        captured["excluded_tiers"] = set(k.get("excluded_tiers") or set())
        captured["trials"] = trials
        return {"accepted": 0, "queued": 0, "rejected": 0, "total": 0, "trials": 0}
    monkeypatch.setattr(fd, "run_find_digest", _fake_digest)

    rc = cli.main(["find", "glp1", "--retmax", "5", "--store", str(store), "--config", str(cfg)])
    assert rc == 0
    assert captured["excluded_tiers"] == {SYNTHESIS}
    assert captured.get("ct_called") is True


def test_flag_overrides_config_focus(tmp_path, monkeypatch):
    # --focus all overrides config design_screen.focus=rwd -> trials fetched.
    store = _seed_store(tmp_path)
    cfg = _config(tmp_path, design_screen={"focus": "rwd"})
    captured = {}

    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [])
    monkeypatch.setattr(
        ct, "search_clinicaltrials",
        lambda *a, **k: (captured.__setitem__("ct_called", True) or []))
    monkeypatch.setattr(
        fd, "run_find_digest",
        lambda records, trials, *a, **k: {"accepted": 0, "queued": 0,
                                          "rejected": 0, "total": 0, "trials": 0})

    rc = cli.main(["find", "glp1", "--retmax", "5", "--store", str(store),
                   "--config", str(cfg), "--focus", "all"])
    assert rc == 0
    assert captured.get("ct_called") is True
