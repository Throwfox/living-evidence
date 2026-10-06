import json
from living_evidence.tools.schema.cli import _build_normalizer, main
from living_evidence.agent.bioportal_normalizer import BioPortalFirstNormalizer
from living_evidence.agent.openrouter_normalizer import OpenRouterFieldNormalizer
from living_evidence.agent.dual_normalizer import DualFieldNormalizer
from living_evidence.tools.normalize.resilience import normalizer_identity


def test_no_bioportal_flag_returns_plain_base():
    nz = _build_normalizer({}, "or-key")
    assert isinstance(nz, OpenRouterFieldNormalizer)


def test_bioportal_first_with_key_wraps_base():
    cfg = {"bioportal_api_key": "bp-key", "normalize": {"bioportal_first": True}}
    nz = _build_normalizer(cfg, "or-key")
    assert isinstance(nz, BioPortalFirstNormalizer)
    assert isinstance(nz._fallback, OpenRouterFieldNormalizer)


def test_bioportal_cache_identity_changes_when_service_becomes_configured():
    without_key = _build_normalizer(
        {"bioportal_api_key": "REPLACE_ME",
         "normalize": {"bioportal_first": True}}, "or-key")
    with_key = _build_normalizer(
        {"bioportal_api_key": "real-bioportal-key",
         "normalize": {"bioportal_first": True}}, "or-key")

    without_identity = normalizer_identity(without_key)
    with_identity = normalizer_identity(with_key)

    assert without_identity["service_configured"] is False
    assert with_identity["service_configured"] is True
    assert without_identity != with_identity


def test_bioportal_first_wraps_dual_fallback():
    cfg = {"bioportal_api_key": "bp-key",
           "normalize": {"bioportal_first": True, "dual": True}}
    nz = _build_normalizer(cfg, "or-key")
    assert isinstance(nz, BioPortalFirstNormalizer)
    assert isinstance(nz._fallback, DualFieldNormalizer)


def test_bioportal_first_without_key_degrades_to_base(capsys):
    cfg = {"normalize": {"bioportal_first": True}}        # no bioportal_api_key
    nz = _build_normalizer(cfg, "or-key")
    assert isinstance(nz, OpenRouterFieldNormalizer)      # unwrapped
    warn = json.loads(capsys.readouterr().out.strip())
    assert "bioportal_api_key" in warn["warning"]


def test_custom_ontologies_passed_through():
    cfg = {"bioportal_api_key": "bp-key",
           "normalize": {"bioportal_first": True, "bioportal_ontologies": ["RXNORM"]}}
    nz = _build_normalizer(cfg, "or-key")
    assert nz._ontologies == ("RXNORM",)


def test_normalize_flag_forces_bioportal(tmp_path, monkeypatch):
    # config with the key but bioportal_first false; --bioportal must force the wrap
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"openrouter_api_key": "or", "bioportal_api_key": "bp",
                               "normalize": {"bioportal_first": False}}))
    captured = {}
    def fake_build(c, k):
        captured["bioportal_first"] = c.get("normalize", {}).get("bioportal_first")
        raise SystemExit(0)            # stop before the real run_normalize/network
    monkeypatch.setattr("living_evidence.tools.schema.cli._build_normalizer", fake_build)
    try:
        main(["normalize", "--store", str(tmp_path), "--config", str(cfg), "--bioportal"])
    except SystemExit:
        pass
    assert captured["bioportal_first"] is True
