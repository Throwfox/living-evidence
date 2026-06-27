"""Fill the committed static template with store data -> review-<slug>.html.
NO model involvement: read store, serialize, splice into the __DATA__ token. The
template owns all layout/CSS/JS; this only injects data."""
from __future__ import annotations

import json
from pathlib import Path

from living_evidence.tools.normalize.vocab import Vocab, VOCAB_ROOT
from living_evidence.tools.review.identity import study_content_key
from living_evidence.tools.pipeline.extract_run import local_fulltext
from living_evidence.tools.schema.mdio import read_node

_TEMPLATE = Path(__file__).with_name("template.html")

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


def _claim_payload(c, meta_by_dim: dict | None = None) -> dict:
    fn = c.finding
    m = meta_by_dim or {}
    return {
        "content_key": c.content_key, "claim_id": c.claim_id, "study_id": c.study_id,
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
        "needs_review": c.needs_review,
    }


def generate_review_html(store_dir: str | Path, slug: str,
                         vocab_root: Path | None = None) -> Path:
    store = Path(store_dir)
    meta_by_dim, vocab_rows = _load_vocabs(Path(vocab_root) if vocab_root else VOCAB_ROOT)

    claims_by_study: dict[str, list] = {}
    for cf in sorted((store / "claims").glob("c_*.json")):
        c = read_node(cf)
        claims_by_study.setdefault(c.study_id, []).append(c)

    studies = []
    for sf in sorted((store / "studies").glob("s_*.json")):
        s = read_node(sf)
        # Source panel must show what the EXTRACTOR read, not the abstract: reuse
        # extract's resolver so a dropped .txt/.md full text (non-PMC) is shown,
        # not just .xml. Falls back to the abstract only when no full text exists.
        fulltext = local_fulltext(store / "fulltext", s.study_id) or (s.body or "")
        studies.append({
            "content_key": study_content_key(s.identifiers), "study_id": s.study_id,
            "title": s.title, "study_type": s.study_type,
            "study_class": s.study_class, "study_design": s.study_design,
            "links": _links(s.identifiers),
            "fulltext": fulltext,
            "synthesis": (s.synthesis.model_dump() if s.synthesis else None),
            "claims": [_claim_payload(c, meta_by_dim) for c in claims_by_study.get(s.study_id, [])],
        })

    # Review is claim-by-claim: only studies with extracted claims belong in the
    # UI (studies still awaiting full text have nothing to verify).
    studies = [s for s in studies if s["claims"]]
    payload = json.dumps({"slug": slug, "studies": studies, "vocab": vocab_rows},
                         ensure_ascii=False)
    payload = payload.replace("</", "<\\/")
    html = _TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", payload)
    out = store / f"review-{slug}.html"
    out.write_text(html, encoding="utf-8")
    return out
