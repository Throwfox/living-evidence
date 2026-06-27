"""Cross-link publication study nodes with trial surveillance nodes (in place).

Two directions:
  - A trial's RESULT/DERIVED pmid that matches a study -> the study gets a
    `reports_results` TrialRef (upgrading any prior `declared_by_pub`), and the
    trial records the study_id.
  - A study that declares an NCT (from its own metadata) that we also hold as a
    trial -> the trial records the study_id (back-fill).
"""
from __future__ import annotations

from living_evidence.tools.schema.models import Study, Trial, TrialRef


def link_studies_trials(studies: list[Study], trials: list[Trial]) -> tuple[list[Study], list[Trial]]:
    by_pmid = {s.identifiers["pmid"]: s for s in studies if s.identifiers.get("pmid")}
    by_nct = {t.nct: t for t in trials}

    # Direction 1: trial result pmids -> studies
    for t in trials:
        for pmid in t.result_pmids:
            s = by_pmid.get(pmid)
            if s is None:
                continue
            existing = next((r for r in s.trials if r.nct == t.nct), None)
            if existing is None:
                s.trials.append(TrialRef(nct=t.nct, relation="reports_results"))
            else:
                existing.relation = "reports_results"
            if s.study_id not in t.studies:
                t.studies.append(s.study_id)

    # Direction 2: study-declared NCTs -> back-fill trial.studies
    for s in studies:
        for ref in s.trials:
            t = by_nct.get(ref.nct)
            if t is not None and s.study_id not in t.studies:
                t.studies.append(s.study_id)

    return studies, trials
