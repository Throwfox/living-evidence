"""Which server each model is called on.

Every model is called through OpenRouter, unless config.json lists it under another
OpenAI-compatible server:

    "model_servers": {"campus": {"base_url": "https://llm.example.org/v1", "api_key": "...",
                                 "models": ["demo-27b", "demo-120b"], "timeout": 300,
                                 "max_parallel": 4}}

This module only reads the settings and says, for a model, the address, the headers and the
fields of its request (`ModelAccess.route`). Sending is `agent/model_call.py`. A block that
cannot be read stops a run (`ModelServerError`): its models must never end up at OpenRouter
because of a typing error. No message and no printed form of these objects holds a key.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from living_evidence.tools.config import PLACEHOLDERS, is_count

OPENROUTER = "OpenRouter"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MAX_PARALLEL = 4                       # calls one server gets at the same time
DEFAULT_TIMEOUT = 300.0                        # seconds; a reply comes only when it is complete
_ONLY_OPENROUTER = frozenset({"provider", "usage", "reasoning"})


class ModelServerError(ValueError):
    """`model_servers` in the settings cannot be used as it is written."""


def _headers(key: str) -> dict[str, str]:
    return {**({"Authorization": f"Bearer {key}"} if key else {}), "Content-Type": "application/json"}


@dataclass(frozen=True)
class ModelServer:
    name: str
    base_url: str
    models: tuple[str, ...]
    api_key: str = field(default="", repr=False)
    timeout: float = DEFAULT_TIMEOUT
    max_parallel: int = DEFAULT_MAX_PARALLEL

    @property
    def headers(self) -> dict[str, str]:
        return _headers(self.api_key)


@dataclass(frozen=True)
class Route:
    """Where one model's calls go. `server` is None for OpenRouter."""
    url: str
    headers: Mapping[str, str] = field(repr=False)
    server: ModelServer | None = None
    max_parallel: int = DEFAULT_MAX_PARALLEL

    def fields(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """The request in the words this server knows. OpenRouter gets it unchanged."""
        if self.server is None:
            return dict(payload)
        kept = {name: value for name, value in payload.items() if name not in _ONLY_OPENROUTER}
        reasoning = payload.get("reasoning")
        if isinstance(reasoning, Mapping) and reasoning.get("effort"):
            kept["reasoning_effort"] = reasoning["effort"]
        return kept


# ---- the settings ----------------------------------------------------------------------

def _is_address(value: Any) -> bool:
    try:
        parts = urlsplit(value) if isinstance(value, str) else None
        return bool(parts and parts.scheme in ("http", "https") and parts.hostname)
    except ValueError:
        return False


def _count_problem(value: Any, name: str) -> str | None:
    return None if is_count(value) else f"{name} must be a whole number, 1 or more"


def _read_one(name: str, entry: Any) -> ModelServer | str:
    """The server, or what is wrong with its entry (never its value)."""
    where = f"model_servers.{name}"
    if not isinstance(entry, Mapping):
        return f"{where} must be a block with base_url, api_key and models"
    if not _is_address(entry.get("base_url")):
        return f"{where}.base_url must be a web address that starts with http:// or https://"
    models = entry.get("models")
    if not (isinstance(models, list) and models and all(isinstance(m, str) and m.strip() for m in models)):
        return f"{where}.models must be a list with at least one model name"
    key = entry.get("api_key")
    key = "" if key is None else key.strip() if isinstance(key, str) else key
    # Refused here: Python's own message about a header it cannot send repeats the key.
    if not isinstance(key, str) or (key and not (key.isascii() and key.isprintable())):
        return f"{where}.api_key must be one line of plain characters"
    timeout = entry.get("timeout", DEFAULT_TIMEOUT)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not timeout > 0:
        return f"{where}.timeout must be a number of seconds above zero"
    at_once = entry.get("max_parallel", DEFAULT_MAX_PARALLEL)
    if problem := _count_problem(at_once, f"{where}.max_parallel"):
        return problem
    return ModelServer(name, entry["base_url"].strip().rstrip("/"), tuple(m.strip() for m in models),
                       "" if key in PLACEHOLDERS else key, float(timeout), at_once)


def openrouter_max_parallel(cfg: Mapping[str, Any] | None) -> int:
    return (cfg or {}).get("openrouter_max_parallel", DEFAULT_MAX_PARALLEL)


def read_servers(cfg: Mapping[str, Any] | None) -> tuple[list[ModelServer], list[str]]:
    """The servers in the settings, and what is wrong with where and how calls are sent,
    one line each."""
    wrong = _count_problem(openrouter_max_parallel(cfg), "openrouter_max_parallel")
    servers: list[ModelServer] = []
    problems: list[str] = [wrong] if wrong else []
    block = (cfg or {}).get("model_servers")
    if block is None:
        return servers, problems
    if not isinstance(block, Mapping):
        return servers, [*problems, "model_servers must be a block with one entry for each server"]
    taken: dict[str, str] = {}
    for name, entry in block.items():
        if name.startswith("_"):                 # a comment
            continue
        made = _read_one(name, entry)
        if isinstance(made, str):
            problems.append(made)
            continue
        servers.append(made)
        for model in made.models:
            if taken.setdefault(model, name) != name:
                problems.append(f"model_servers.{name}.models lists {model}, which model_servers.{taken[model]} "
                                "lists too; keep it on one server")
    return servers, problems


def served_models(cfg: Mapping[str, Any] | None) -> set[str]:
    """The models that are called on a server of their own."""
    return {model for server in read_servers(cfg)[0] for model in server.models}


def places(cfg: Mapping[str, Any] | None, models: Iterable[str]) -> dict[str, int]:
    """The servers these models are called on, and how many calls each gets at once."""
    servers = {model: server for server in read_servers(cfg)[0] for model in server.models}
    return {servers[m].name if m in servers else OPENROUTER:
            servers[m].max_parallel if m in servers else openrouter_max_parallel(cfg) for m in models}


def with_server(cfg: Mapping[str, Any] | None, model: str) -> str:
    """The model and the server it is called on, as the settings of a run show it."""
    names = {m: server.name for server in read_servers(cfg)[0] for m in server.models}
    return f"{model} ({names.get(model, OPENROUTER)})"


# ---- what a run needs ------------------------------------------------------------------

class ModelAccess:
    """What the model calls of one run need: the OpenRouter key and the model servers."""

    def __init__(self, openrouter_key: str | None, servers: Iterable[ModelServer] = (),
                 openrouter_max_parallel: int = DEFAULT_MAX_PARALLEL):
        self._key = openrouter_key
        self._openrouter_max_parallel = openrouter_max_parallel
        self._servers = {model: server for server in servers for model in server.models}
        # Models whose server refused a response_format, so that it is not offered on every call.
        self.without_format: set[str] = set()

    def __repr__(self) -> str:
        return f"ModelAccess(servers={sorted({s.name for s in self._servers.values()})})"

    def server(self, model: str) -> ModelServer | None:
        return self._servers.get(model)

    def backend(self, model: str) -> str:
        """What the record of a call says it was sent through."""
        return "model_server" if model in self._servers else "openrouter"

    def route(self, model: str) -> Route:
        server = self._servers.get(model)
        if server is not None:
            return Route(f"{server.base_url}/chat/completions", server.headers, server,
                         server.max_parallel)
        if self._key is None:
            raise ModelServerError(f"openrouter_api_key not set, and no model server lists {model}")
        return Route(OPENROUTER_URL, _headers(self._key), None, self._openrouter_max_parallel)


def model_access(cfg: Mapping[str, Any], models: Iterable[str]) -> ModelAccess | None:
    """What calling these models needs, or None when one of them goes to OpenRouter and
    there is no key for it. Raises ModelServerError when the block cannot be used."""
    servers, problems = read_servers(cfg)
    if problems:
        raise ModelServerError("; ".join(problems))
    key = cfg.get("openrouter_api_key") or None
    access = ModelAccess(key, servers, openrouter_max_parallel(cfg))
    if key is None and any(access.server(model) is None for model in models):
        return None
    return access


def models_for_openrouter(cfg: Mapping[str, Any], models: Iterable[str]) -> list[str]:
    """Which of these models no server lists, each once."""
    served = served_models(cfg)
    return list(dict.fromkeys(model for model in models if model not in served))


def key_needed(cfg: Mapping[str, Any], what: str, models: Iterable[str]) -> str:
    """Why a step cannot run without the OpenRouter key."""
    if not read_servers(cfg)[0]:
        return f"openrouter_api_key not set; {what} needs a model"
    return (f"openrouter_api_key not set; {what} needs it for "
            f"{', '.join(models_for_openrouter(cfg, models))}, which no model server lists")
