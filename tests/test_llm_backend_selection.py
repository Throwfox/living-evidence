from living_evidence.tools.schema.cli import _llm_backend_key, _build_normalizer
from living_evidence.agent.openrouter_normalizer import OpenRouterFieldNormalizer
from living_evidence.agent.openai_client import OpenAIFieldNormalizer
from living_evidence.agent.anthropic_client import AnthropicFieldNormalizer


def test_default_backend_is_openrouter():
    backend, key = _llm_backend_key({"openrouter_api_key": "or-key"})
    assert backend == "openrouter" and key == "or-key"


def test_explicit_openrouter_backend():
    backend, key = _llm_backend_key({"llm_backend": "openrouter", "openrouter_api_key": "or-key"})
    assert backend == "openrouter" and key == "or-key"


def test_openai_backend_resolves_openai_key_not_openrouter():
    backend, key = _llm_backend_key({"llm_backend": "openai", "openrouter_api_key": "or-key",
                                     "openai_api_key": "oa-key"})
    assert backend == "openai" and key == "oa-key"


def test_anthropic_backend_resolves_anthropic_key():
    backend, key = _llm_backend_key({"llm_backend": "anthropic", "anthropic_api_key": "an-key"})
    assert backend == "anthropic" and key == "an-key"


def test_missing_key_for_configured_backend_returns_none():
    backend, key = _llm_backend_key({"llm_backend": "openai"})
    assert backend == "openai" and key is None


def test_build_normalizer_default_is_openrouter():
    n = _build_normalizer({}, "or-key")
    assert isinstance(n, OpenRouterFieldNormalizer)


def test_build_normalizer_picks_openai_backend():
    n = _build_normalizer({"llm_backend": "openai"}, "oa-key")
    assert isinstance(n, OpenAIFieldNormalizer)


def test_build_normalizer_picks_anthropic_backend():
    n = _build_normalizer({"llm_backend": "anthropic"}, "an-key")
    assert isinstance(n, AnthropicFieldNormalizer)


def test_build_normalizer_dual_mode_stays_openrouter_regardless_of_llm_backend():
    from living_evidence.agent.dual_normalizer import DualFieldNormalizer
    n = _build_normalizer({"llm_backend": "openai", "normalize": {"dual": True}}, "or-key")
    assert isinstance(n, DualFieldNormalizer)
