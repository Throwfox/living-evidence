"""Fill the committed static template with store data -> review-<slug>.html.
NO model involvement: read store, serialize, splice into the __DATA__ token. The
template owns all layout/CSS/JS; this only injects data."""
from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from living_evidence.tools.normalize.vocab import Vocab, VOCAB_ROOT
from living_evidence.tools.review.identity import study_content_key
from living_evidence.tools.pipeline.extract_run import (
    fulltext_source_expected, local_fulltext,
)
from living_evidence.tools.review.workload import (
    assessment_for_claim,
    classify_claims,
    decision_key_for_claim,
    human_review_candidate_paths,
    load_recorded_decisions,
)
from living_evidence.tools.schema.mdio import read_node

_TEMPLATE = Path(__file__).with_name("template.html")

_INVALID_SOURCE_NOTICE = (
    "[Full-text source unavailable: the saved source failed identity or "
    "integrity validation. Re-run Extract before reviewing these claims.]"
)

_WORKSPACE_META_VERSION = 1

_FACET_DIM = {
    "population": "populations",
    "intervention": "interventions",
    "comparator": "comparators",
    "outcome": "outcomes",
}


def _load_vocabs(root: Path) -> tuple[dict, dict]:
    """Return (meta, rows) for the four PICO dimensions.

    meta[dim][code] -> {"status": str, "crosswalk": dict}  — for facet enrichment.
    rows[dim] -> [{"code", "label", "status", "crosswalk"}]  — for the vocab panel.
    """
    meta: dict = {}
    rows: dict = {}
    for dim in _FACET_DIM.values():
        v = Vocab.load(dim, root=root)
        meta[dim] = {c: {"status": e.status, "crosswalk": dict(e.crosswalk)}
                     for c, e in v.entries.items()}
        rows[dim] = [{"code": e.code, "label": e.label, "status": e.status,
                      "crosswalk": dict(e.crosswalk)}
                     for e in v.entries.values()]
    return meta, rows


def _links(ids: dict) -> list[dict]:
    out = []
    if ids.get("pmid"):
        out.append({"label": "PubMed", "url": f"https://pubmed.ncbi.nlm.nih.gov/{ids['pmid']}/"})
    if ids.get("doi"):
        out.append({"label": "DOI", "url": f"https://doi.org/{ids['doi']}"})
    if ids.get("pmcid"):
        out.append({"label": "PMC full text",
                    "url": f"https://www.ncbi.nlm.nih.gov/pmc/articles/PMC{ids['pmcid']}/"})
        out.append({"label": "PMC PDF",
                    "url": f"https://www.ncbi.nlm.nih.gov/pmc/articles/PMC{ids['pmcid']}/pdf/"})
    return out


def _facet(f, dim_meta: dict | None = None) -> dict | None:
    if f is None:
        return None
    meta = dim_meta.get(f.code) if (dim_meta and f.code) else None
    return {"label": f.label, "quote": f.quote, "confidence": f.confidence,
            "code": f.code, "code_meta": meta}


def _grade_payload(g) -> dict | None:
    if g is None:
        return None
    def _dom(d):
        return {"level": d.level, "reason": d.reason} if d else None
    re = g.relative_effect
    ae = g.absolute_effect
    return {
        "overall_certainty": g.overall_certainty,
        "risk_of_bias": _dom(g.risk_of_bias), "inconsistency": _dom(g.inconsistency),
        "indirectness": _dom(g.indirectness), "imprecision": _dom(g.imprecision),
        "publication_bias": _dom(g.publication_bias), "large_effect": _dom(g.large_effect),
        "dose_response": _dom(g.dose_response), "plausible_confounding": _dom(g.plausible_confounding),
        "relative_effect": ({"effect": re.effect, "value": re.value, "ci": re.ci} if re else None),
        "absolute_effect": ({"baseline_risk": ae.baseline_risk,
                             "with_intervention": ae.with_intervention,
                             "risk_difference": ae.risk_difference, "unit": ae.unit} if ae else None),
        "n_studies": g.n_studies, "n_participants": g.n_participants,
    }


def _rwe_payload(r) -> dict | None:
    if r is None:
        return None
    c = r.counts
    return {
        "data_source_name": r.data_source_name, "comparator_type": r.comparator_type,
        "design_features": r.design_features,
        "confounding_adjustment_method": r.confounding_adjustment_method,
        "confounders": r.confounders, "analytic_method": r.analytic_method,
        "sensitivity_analyses": r.sensitivity_analyses,
        "negative_control_analyses": r.negative_control_analyses,
        "counts": ({"n_exposed": c.n_exposed, "n_comparator": c.n_comparator,
                    "n_events": c.n_events} if c else None),
    }


def _claim_payload(c, meta_by_dim: dict | None = None,
                   review_workload: dict | None = None) -> dict:
    fn = c.finding
    m = meta_by_dim or {}
    return {
        "content_key": c.content_key,
        "review_key": decision_key_for_claim(c),
        "claim_id": c.claim_id, "study_id": c.study_id,
        "hierarchy": {"claim_family_id": c.claim_family_id,
                      "estimand_id": c.estimand_id, "estimate_id": c.estimate_id,
                      "review_keys": c.review_keys,
                      "schema_version": c.hierarchy_schema_version},
        "estimate_attributes": c.estimate_attributes.model_dump(mode="json"),
        "intervention": _facet(c.intervention, m.get("interventions")),
        "comparator": _facet(c.comparator, m.get("comparators")),
        "outcome": _facet(c.outcome, m.get("outcomes")),
        "population": _facet(c.population, m.get("populations")),
        "finding": ({"effect": fn.effect, "value": fn.value, "ci": fn.ci, "quote": fn.quote}
                    if fn else None),
        "grade": _grade_payload(c.grade),
        "grade_certainty": c.grade_certainty,
        "rwe": _rwe_payload(c.rwe),
        "code_status": c.code_status,
        "relevance": c.relevance.model_dump(mode="json"),
        "content_assessment": c.content_assessment.model_dump(mode="json"),
        "extraction_check": (c.extraction_check.model_dump(mode="json")
                             if c.extraction_check else None),
        "needs_review": (review_workload["human_review_required"]
                         if review_workload is not None else c.needs_review),
        "review_reasons": list(c.review_reasons),
        "review_workload": review_workload,
    }


def _review_workspace_meta_path(output: Path) -> Path:
    return output.with_name(f"{output.name}.meta.json")


def review_workspace_fingerprint(store_dir: str | Path, slug: str,
                                 human_only: bool = False) -> dict:
    """Describe the current review queue with a deterministic input digest.

    The generated review page is a derived, static artifact.  This fingerprint
    lets the web interface refresh it when Claim curation or imported human
    decisions change the actionable queue.
    """
    store = Path(store_dir)
    claim_rows = [(path, read_node(path))
                  for path in human_review_candidate_paths(store)]
    claims = [claim for _, claim in claim_rows]
    decisions = load_recorded_decisions(store, slug)
    assessments = classify_claims(claims, recorded_decisions=decisions)
    selected = [
        (path, claim, assessment_for_claim(assessments, claim))
        for path, claim in claim_rows
        if not human_only
        or assessment_for_claim(assessments, claim)["human_review_required"]
    ]

    digest = sha256()
    digest.update(f"review-workspace-v{_WORKSPACE_META_VERSION}\0{slug}\0{human_only}".encode())
    digest.update(_TEMPLATE.read_bytes())
    decisions_path = store / "reviews" / f"{slug}.json"
    if decisions_path.is_file():
        digest.update(decisions_path.read_bytes())

    study_ids: set[str] = set()
    for path, claim, assessment in sorted(
            selected, key=lambda row: (decision_key_for_claim(row[1]), row[1].claim_id)):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
        digest.update(json.dumps(assessment, sort_keys=True, ensure_ascii=False).encode())
        study_ids.add(claim.study_id)

    for study_id in sorted(study_ids):
        study_path = store / "studies" / f"{study_id}.json"
        if study_path.is_file():
            digest.update(study_path.read_bytes())

    # Full text is displayed beside each Claim.  File metadata keeps the cache
    # synchronized when a source is replaced or newly recovered.
    fulltext_root = store / "fulltext"
    if fulltext_root.is_dir():
        for path in sorted(fulltext_root.rglob("*")):
            if not path.is_file() or not any(study_id in path.as_posix()
                                             for study_id in study_ids):
                continue
            stat = path.stat()
            digest.update(str(path.relative_to(store)).encode())
            digest.update(f"\0{stat.st_size}\0{stat.st_mtime_ns}".encode())

    return {
        "version": _WORKSPACE_META_VERSION,
        "signature": digest.hexdigest(),
        "human_only": human_only,
        "claims": len(selected),
        "studies": len(study_ids),
    }


def ensure_review_html_current(store_dir: str | Path, slug: str,
                               human_only: bool = False) -> Path | None:
    """Refresh an existing review workspace when its source queue changed."""
    store = Path(store_dir)
    output = store / f"review-{slug}.html"
    if not output.is_file():
        return None
    expected = review_workspace_fingerprint(store, slug, human_only=human_only)
    meta_path = _review_workspace_meta_path(output)
    try:
        recorded = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        recorded = {}
    if recorded == expected:
        return output
    return generate_review_html(store, slug=slug, human_only=human_only)


def generate_review_html(store_dir: str | Path, slug: str,
                         vocab_root: Path | None = None,
                         human_only: bool = False) -> Path:
    store = Path(store_dir)
    meta_by_dim, vocab_rows = _load_vocabs(Path(vocab_root) if vocab_root else VOCAB_ROOT)

    claims = [read_node(cf) for cf in human_review_candidate_paths(store)]
    assessments = classify_claims(
        claims, recorded_decisions=load_recorded_decisions(store, slug))
    claims_by_study: dict[str, list] = {}
    for c in claims:
        if human_only and not assessment_for_claim(assessments, c)["human_review_required"]:
            continue
        claims_by_study.setdefault(c.study_id, []).append(c)

    studies = []
    for sf in sorted((store / "studies").glob("s_*.json")):
        s = read_node(sf)
        # Source panel must show what the EXTRACTOR read, not the abstract: reuse
        # extract's resolver so a dropped .txt/.md full text (non-PMC) is shown,
        # not just .xml. Falls back to the abstract only when no full text exists.
        fulltext_dir = store / "fulltext"
        fulltext = local_fulltext(fulltext_dir, s.study_id, study=s)
        if fulltext is not None:
            fulltext_status = "verified"
        elif fulltext_source_expected(fulltext_dir, s.study_id):
            fulltext = _INVALID_SOURCE_NOTICE
            fulltext_status = "invalid_or_unavailable"
        else:
            fulltext = s.body or ""
            fulltext_status = "abstract_only"
        studies.append({
            "content_key": study_content_key(s.identifiers), "study_id": s.study_id,
            "title": s.title, "study_type": s.study_type,
            "study_class": s.study_class, "study_design": s.study_design,
            "links": _links(s.identifiers),
            "fulltext": fulltext, "fulltext_status": fulltext_status,
            "synthesis": (s.synthesis.model_dump() if s.synthesis else None),
            "claims": [_claim_payload(c, meta_by_dim,
                                      assessment_for_claim(assessments, c))
                       for c in claims_by_study.get(s.study_id, [])],
        })

    # Review is claim-by-claim: only studies with extracted claims belong in the
    # UI (studies still awaiting full text have nothing to verify).
    studies = [s for s in studies if s["claims"]]
    payload = json.dumps({"slug": slug, "studies": studies, "vocab": vocab_rows},
                         ensure_ascii=False)
    payload = payload.replace("</", "<\\/")
    html = _TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", payload)
    out = store / f"review-{slug}.html"
    temp = out.with_name(f".{out.name}.{uuid4().hex}.tmp")
    temp.write_text(html, encoding="utf-8")
    temp.replace(out)
    metadata = review_workspace_fingerprint(store, slug, human_only=human_only)
    meta_path = _review_workspace_meta_path(out)
    meta_temp = meta_path.with_name(f".{meta_path.name}.{uuid4().hex}.tmp")
    meta_temp.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    meta_temp.replace(meta_path)
    return out
