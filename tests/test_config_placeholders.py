"""An unedited copy of config.example.json must behave like a config with no keys."""
import json

from living_evidence.tools.config import load_config


def test_placeholder_values_are_dropped(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "ncbi_api_key": "REPLACE_ME", "openrouter_api_key": "sk-real",
        "relevance_judge": {"reviewer_a_model": "a/b"},
    }), encoding="utf-8")
    cfg = load_config(path)
    assert "ncbi_api_key" not in cfg
    assert cfg["openrouter_api_key"] == "sk-real"
    assert cfg["relevance_judge"] == {"reviewer_a_model": "a/b"}


def test_missing_config_file_is_an_empty_config(tmp_path):
    assert load_config(tmp_path / "absent.json") == {}


def test_find_does_not_send_placeholder_keys(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "citation_verify_cmd": ["true"],
        "ncbi_api_key": "REPLACE_ME", "openrouter_api_key": "REPLACE_ME",
    }), encoding="utf-8")

    import living_evidence.agent.dual_reviewer_judge as judge_module
    import living_evidence.tools.sources.clinicaltrials as ct
    import living_evidence.tools.sources.pubmed as pm
    seen = {}

    def search(*_args, **kwargs):
        seen["api_key"] = kwargs.get("api_key")
        return []

    def forbidden(*_args, **_kwargs):
        raise AssertionError("a placeholder key must not start paid screening")

    monkeypatch.setattr(pm, "search_pubmed", search)
    monkeypatch.setattr(ct, "search_clinicaltrials", lambda *a, **k: [])
    monkeypatch.setattr(judge_module, "DualReviewerRelevanceJudge", forbidden)

    from living_evidence.tools.schema.cli import main
    rc = main(["find", "glp-1 cancer", "--scope", "GLP-1 AND cancer", "--retmax", "5",
               "--store", str(tmp_path / "store"), "--config", str(cfg)])
    assert rc == 0
    assert seen["api_key"] is None


def test_every_command_drops_placeholder_keys(tmp_path, monkeypatch, capsys):
    # fidelity must not build a real judge from the example config's placeholder key.
    from living_evidence.tools.schema.cli import main
    store = tmp_path / "store"
    assert main(["init", str(store), "--query", "q"]) == 0
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"openrouter_api_key": "REPLACE_ME"}), encoding="utf-8")
    import living_evidence.agent.openrouter_fidelity as fidelity_agent

    def forbidden(*_args, **_kwargs):
        raise AssertionError("a placeholder key must not reach a model client")

    monkeypatch.setattr(fidelity_agent, "OpenRouterFidelityJudge", forbidden)
    capsys.readouterr()
    main(["fidelity", "--store", str(store), "--config", str(cfg), "--quiet"])


def test_web_app_config_drops_placeholder_keys(tmp_path):
    from living_evidence.tools.config import strip_placeholders
    assert strip_placeholders({"ncbi_api_key": "REPLACE_ME", "x": 1}) == {"x": 1}
    assert strip_placeholders(["not", "a", "dict"]) == ["not", "a", "dict"]
