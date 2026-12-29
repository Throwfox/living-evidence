"""Why a study has no full text, in words, and what a person can do about it."""
from __future__ import annotations

from typing import Any

LABELS = {
    "tdm_only": "TDM-only source",
    "transient_error": "Temporary retrieval failure",
    "access_denied": "Automated access denied",
    "not_found": "No available source found",
    "identity_mismatch": "Source belongs to a different study",
    "identity_ambiguous": "Source identity needs review",
    "invalid_fulltext": "Source has no usable full text",
    "license_unknown": "Source license needs review",
    "not_open_access": "No open-access copy found",
    "closed_access": "No open-access copy found",
    "license_ambiguous": "Source license needs review",
    "oa_landing_only": "Repository page found; no usable document",
    "doi_oa_not_configured": "Unpaywall contact email not configured",
    "invalid_source_url": "Source link is invalid",
    "not_checked": "No saved source check",
    "source_file_missing": "Previously recorded source file is missing",
    "index_unreadable": "Saved source index could not be read",
    "upload_unusable": "Uploaded file changed, or does not match this study",
}
NO_EMAIL = LABELS["doi_oa_not_configured"]             # a setting, so never one study's own reason

_ADD = "Open each article from its row below and add its PDF."
_FIX = {
    "access_denied": "These sites refuse automatic downloads. " + _ADD,
    "transient_error": "Fetch open full text again later.",
    "not_checked": "Fetch open full text to look for it.",
    "source_file_missing": "Fetch open full text again, or add the PDFs below.",
    "index_unreadable": "Fetch open full text again.",
    "upload_unusable": "Add the PDFs again below.",
}
_FIX_OF = {LABELS[code]: fix for code, fix in _FIX.items()}


def shared_reasons(missing: list[dict[str, Any]]) -> list[str]:
    """The reasons to give once instead of on every row: a missing setting, and whatever holds
    for each of several studies."""
    given = [list(study.get("reasons") or []) for study in missing]
    shared = [NO_EMAIL] if any(NO_EMAIL in reasons for reasons in given) else []
    if len(given) > 1:
        shared += [r for r in dict.fromkeys(given[0]) if r != NO_EMAIL and all(r in reasons for reasons in given)]
    return shared


def with_fixes(shared: list[str], *, email_set: bool) -> list[dict[str, Any]]:
    """Each shared reason with what to do about it; reasons with the same answer together."""
    found: dict[str, list[str]] = {}
    for reason in shared:
        if reason == NO_EMAIL:
            fix = ("The address has been added since. Fetch open full text again to search Unpaywall too." if email_set else
                   "Add your email address as unpaywall_email in config.json, then fetch open full text again. "
                   "Unpaywall, a free list of open copies, asks for one with each search.")
        else:
            fix = _FIX_OF.get(reason, _ADD)
        found.setdefault(fix, []).append(reason)
    return [{"reasons": reasons, "fix": fix, "setting": NO_EMAIL in reasons} for fix, reasons in found.items()]
