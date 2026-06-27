"""Normalized cross-adapter record (pre-dedup)."""
from __future__ import annotations

from pydantic import BaseModel, Field


class SourceRecord(BaseModel):
    source: str                      # "pubmed" | "clinicaltrials"
    venue_type: str                  # schema VenueType wire value
    pmid: str | None = None
    doi: str | None = None
    title: str | None = None
    year: int | None = None
    abstract: str | None = None
    raw_id: str | None = None        # the adapter's native id (e.g. pmid or nct)
    nct_refs: list[str] = Field(default_factory=list)  # NCTs this publication declares
    pub_types: list[str] = Field(default_factory=list)  # PubMed PublicationType values


class TrialRecord(BaseModel):
    """Normalized ClinicalTrials.gov record (feeds the trials/ surveillance track)."""
    nct: str
    title: str | None = None
    status: str | None = None       # CT.gov overallStatus
    start_year: int | None = None
    result_pmids: list[str] = Field(default_factory=list)  # RESULT + DERIVED only
