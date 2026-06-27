"""Core data models — CitationQuery, CanonicalRecord, VerificationRecord."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

# Publication-type tags emitted by sources. These describe the paper itself.
PublicationType = Literal[
    "Journal Article",
    "Review",
    "Book",
    "Chapter",
    "Preprint",
    "Conference Proceeding",
    "Policy Document",
    "Retracted Publication",
    "Retraction Of Publication",
    "Corrigendum",
    "Erratum",
    "Expression Of Concern",
    "Withdrawn",
    "Comment",
    "Letter",
]

VerificationStatus = Literal[
    "verified",
    "metadata_mismatch",
    "inferred",
    "missing",
    "stub",
]

SourceOfTruth = Literal[
    "pubmed", "crossref", "nap", "bookshelf", "doi_org", "cache",
]


class CitationQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    raw: str
    hints: dict = Field(default_factory=dict)
    prefer_corrigendum: bool = False
    source_path: Optional[Path] = None
    source_line: Optional[int] = None


class CanonicalRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pmid: Optional[str] = None
    doi: Optional[str] = None
    nbk_id: Optional[str] = None
    title: str
    authors: list[str]
    journal: Optional[str] = None
    container_title: Optional[str] = None
    year: int
    volume: Optional[str] = None
    issue: Optional[str] = None
    pages: Optional[str] = None
    publication_type: list[str] = Field(default_factory=list)
    url: Optional[str] = None


class VerificationRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: CitationQuery
    status: VerificationStatus
    canonical: Optional[CanonicalRecord]
    source_of_truth: Optional[SourceOfTruth]
    confidence: Literal["high", "medium", "low"]
    warnings: list[str] = Field(default_factory=list)
    diff: Optional[dict] = None
    cache_hit: bool = False
    fetched_at: datetime
    formatted: dict[str, str] = Field(default_factory=dict)
