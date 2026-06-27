"""Build Trial nodes (the surveillance track) from ClinicalTrials.gov records."""
from __future__ import annotations

from living_evidence.tools.schema.models import Trial
from living_evidence.tools.sources.records import TrialRecord


def trials_from_records(records: list[TrialRecord]) -> list[Trial]:
    """One Trial per NCT; merge result PMIDs across duplicate NCT records."""
    by_nct: dict[str, Trial] = {}
    for r in records:
        existing = by_nct.get(r.nct)
        if existing is None:
            by_nct[r.nct] = Trial(
                trial_id="t_" + r.nct, nct=r.nct, title=r.title,
                status=r.status, start_year=r.start_year,
                result_pmids=sorted(set(r.result_pmids)),
            )
        else:
            existing.result_pmids = sorted(set(existing.result_pmids) | set(r.result_pmids))
    return list(by_nct.values())
