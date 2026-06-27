"""Venue-type classification heuristics (currently: preprint-server DOI prefixes)."""
from __future__ import annotations

# Known preprint-server DOI prefixes. 10.1101 = bioRxiv/medRxiv (Cold Spring Harbor);
# 10.64898 = the newer medRxiv/bioRxiv prefix; others are common preprint servers.
_PREPRINT_DOI_PREFIXES = (
    "10.1101/",    # bioRxiv / medRxiv (legacy)
    "10.64898/",   # bioRxiv / medRxiv (current)
    "10.21203/",   # Research Square
    "10.20944/",   # Preprints.org
    "10.31219/",   # OSF Preprints
    "10.31234/",   # PsyArXiv
    "10.26434/",   # ChemRxiv
    "10.48550/",   # arXiv
)


def classify_venue(doi: str | None, default: str = "peer-reviewed-journal") -> str:
    """Return 'preprint' if the DOI is from a known preprint server, else `default`."""
    if doi:
        low = doi.strip().lower()
        if any(low.startswith(p) for p in _PREPRINT_DOI_PREFIXES):
            return "preprint"
    return default
