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


def test_section_returns_empty_when_config_missing(monkeypatch, tmp_path):
    """Optional settings must not crash a lookup when there is no config.json."""
    config.invalidate_cache()
    monkeypatch.setenv("OBSIDIAN_VAULT", str(tmp_path))
    assert config.section("citation_verify") == {}


def test_default_home_is_under_the_current_users_home(monkeypatch):
    """With no override the tool must not point at another person's machine."""
    monkeypatch.delenv("OBSIDIAN_VAULT", raising=False)
    assert config.vault_path() == Path.home() / ".citation-verify"


def test_placeholder_key_from_an_example_config_counts_as_unset(monkeypatch, tmp_path):
    """An unedited example config must not send 'REPLACE_ME' to NCBI as a key."""
    config.invalidate_cache()
    (tmp_path / "config.json").write_text(json.dumps({"ncbi_api_key": "REPLACE_ME"}))
    monkeypatch.setenv("OBSIDIAN_VAULT", str(tmp_path))
    assert config.get("ncbi_api_key") is None
