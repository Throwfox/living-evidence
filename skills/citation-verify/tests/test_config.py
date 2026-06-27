import json
import pytest
from pathlib import Path
from citation_verify import config


def test_load_config_reads_vault_config(tmp_path, monkeypatch):
    config.invalidate_cache()
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "ncbi_api_key": "TEST_KEY",
        "citation_verify": {"crossref_mailto": "bianji@iu.edu"},
    }))
    monkeypatch.setenv("OBSIDIAN_VAULT", str(tmp_path))
    loaded = config.load_config()
    assert loaded["ncbi_api_key"] == "TEST_KEY"
    assert loaded["citation_verify"]["crossref_mailto"] == "bianji@iu.edu"


def test_get_with_default(monkeypatch, tmp_path):
    config.invalidate_cache()
    (tmp_path / "config.json").write_text("{}")
    monkeypatch.setenv("OBSIDIAN_VAULT", str(tmp_path))
    assert config.get("ncbi_api_key", default=None) is None


def test_missing_config_raises(monkeypatch, tmp_path):
    config.invalidate_cache()
    monkeypatch.setenv("OBSIDIAN_VAULT", str(tmp_path))
    with pytest.raises(FileNotFoundError):
        config.load_config()
