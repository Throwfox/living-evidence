"""Deterministic source-availability probe for SKILL.md's resource-path step.

Embase and WoS are always selectable: with an API key they run through
`cli.py search`; without one the user exports RIS and we parse it. Only the
mechanism differs, so `manual_export` is True for both regardless of keys.
"""
from __future__ import annotations

from collections.abc import Mapping


def check_sources(env: Mapping[str, str], *, paperclip_authenticated: bool) -> dict[str, dict]:
    def has(key: str) -> bool:
        return bool(env.get(key))

    return {
        "pubmed": {"api": True, "manual_export": False, "note": "E-utilities"},
        "medline": {"api": True, "manual_export": False, "note": "E-utilities + medline[sb]"},
        "web": {"api": True, "manual_export": False, "note": "fallback only"},
        "database": {"api": False, "manual_export": True, "note": "user supplies a .csv/.xlsx path"},
        "paperclip": {"api": paperclip_authenticated, "manual_export": False,
                      "note": "" if paperclip_authenticated else "run `paperclip login`"},
        "embase": {"api": has("ELSEVIER_API_KEY"), "manual_export": True, "insttoken": has("ELSEVIER_INSTTOKEN"),
                   "note": "" if has("ELSEVIER_API_KEY")
                   else "Set ELSEVIER_API_KEY, or export RIS from embase.com -> cli.py embase-parse"},
        "wos": {"api": has("WOS_STARTER_API_KEY"), "manual_export": True,
                "note": "" if has("WOS_STARTER_API_KEY")
                else "Set WOS_STARTER_API_KEY, or export RIS from webofscience.com -> cli.py wos-parse"},
        "scopus": {"api": has("SCOPUS_API_KEY"), "manual_export": False,
                   "note": "" if has("SCOPUS_API_KEY") else "Set SCOPUS_API_KEY"},
    }


def apply_to_state(state, sources: dict[str, dict]) -> None:
    state.embase_config = {"api_key_present": sources["embase"]["api"],
                           "insttoken_present": sources["embase"]["insttoken"]}
    state.wos_config = {"api_key_present": sources["wos"]["api"]}
