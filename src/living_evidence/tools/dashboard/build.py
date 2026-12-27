"""Build the self-contained static dashboard.html from a store.

NO model involvement: read the store and synthesis artifacts,
assemble a JSON payload, splice it into the committed template's __DATA__ token.
Fail-soft: a missing artifact disables its tab (present=false), never raises.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from living_evidence.tools.dashboard.networks import data_networks
from living_evidence.tools.file_memory import shared_node
from living_evidence.tools.logo import svg_data_uri
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.claims.curation import active_claim_paths

_TEMPLATE = Path(__file__).with_name("template.html")


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _study_labels(store: Path) -> dict:
    labels = {}
    for sf in sorted((store / "studies").glob("s_*.json")):
        try:
            s = read_node(sf)
        except Exception:
            continue
        labels[s.study_id] = s.title or s.study_id
    return labels


def _questions(store: Path, claim_nodes=None) -> list:
    qdir = store / "canonical_question"
    claim_study = {}
    claims = claim_nodes
    if claims is None:
        claims = []
        for cf in active_claim_paths(store):
            try:
                claims.append(read_node(cf))
            except Exception:
                continue
    for c in claims:
        claim_study[c.claim_id] = c.study_id
    out = []
    for qf in sorted(qdir.glob("q_*.json")):
        try:
            q = read_node(qf)
        except Exception:
            continue
        all_claim_ids = [*q.answered_by, *q.narrative_answered_by]
        sids = {claim_study.get(cid) for cid in all_claim_ids} - {None}
        out.append({
            "question_id": q.question_id, "label": q.label or q.question_id,
            "key": {"population": q.key.population, "intervention": q.key.intervention,
                    "comparator": q.key.comparator, "outcome": q.key.outcome,
                    "study_system": q.key.study_system.value if q.key.study_system else None},
            "status": q.status, "n_studies": len(sids),
            "code_validation_status": q.code_validation_status,
            "completeness_status": q.completeness_status,
            "formal_synthesis_eligible": q.formal_synthesis_eligible,
            "formal_synthesis_exclusions": q.formal_synthesis_exclusions,
            "quantitative_groups": q.quantitative_groups,
            "n_quantitative_groups": len(q.quantitative_groups),
            "n_claims": len(all_claim_ids),
            "n_quantitative_claims": len(q.answered_by),
            "n_narrative_claims": len(q.narrative_answered_by)})
    return out


def _claim_question_map(store: Path) -> dict:
    """claim_id -> question_id, from every CanonicalQuestion's answered_by."""
    out = {}
    for qf in sorted((store / "canonical_question").glob("q_*.json")):
        try:
            q = read_node(qf)
        except Exception:
            continue
        for cid in q.answered_by:
            out[cid] = q.question_id
    return out


def _finding_summary(finding) -> str | None:
    if finding is None:
        return None
    if finding.effect and finding.value is not None:
        summary = f"{finding.effect} {finding.value}"
        if finding.ci and len(finding.ci) == 2:
            summary += f" [{finding.ci[0]}, {finding.ci[1]}]"
        return summary
    return finding.direction


def _claims(store: Path, claim_nodes=None) -> list:
    """Per-claim data the dashboard needs for the role filter -- one entry
    per claim, tagged with its (derived, not persisted) analysis role."""
    from living_evidence.tools.claims.role import claim_role
    question_of = _claim_question_map(store)
    out = []
    claims = claim_nodes
    if claims is None:
        claims = []
        for cf in active_claim_paths(store):
            try:
                claims.append(read_node(cf))
            except Exception:
                continue
    for c in claims:
        out.append({
            "claim_id": c.claim_id, "study_id": c.study_id,
            "claim_family_id": c.claim_family_id,
            "estimand_id": c.estimand_id, "estimate_id": c.estimate_id,
            "question_id": question_of.get(c.claim_id),
            "role": claim_role(c), "finding_summary": _finding_summary(c.finding),
        })
    return out


def _analysis_names(synthesis: dict | None, claims: list) -> dict[str, str]:
    """What the paper calls each subgroup or sensitivity analysis: its name and who is in it."""
    estimates, names = (synthesis or {}).get("estimates") or {}, {}
    for claim in claims:
        kind = ((estimates.get(claim.claim_id) or {}).get("analysis") or {}).get("analysis_type")
        if kind not in ("subgroup", "sensitivity"):
            continue
        attributes = claim.estimate_attributes
        parts = [attributes.analysis_id, attributes.analysis_population] if attributes else []
        names[claim.claim_id] = " · ".join(dict.fromkeys(
            [part.strip() for part in parts if part and part.strip()] or [claim.population.label]))
    return names


# What the reader is told about an abstract that needs care; kinds that speak about the
# extraction and not about the abstract are left to the Abstract check's own page.
_ABSTRACT_MIND = {"overclaim": "claims more", "caveat_omitted": "leaves out a caveat",
                  "unsupported": "states a result that could not be settled",
                  "not_in_paper": "gives a result not found in the paper"}


def _abstract_checks(store: Path) -> dict[str, dict]:
    """By study: what a reader should mind about its abstract, or nothing. A check a
    person has reviewed is settled, unless they flagged it."""
    from living_evidence.tools.fidelity.results import abstract_results
    found = {}
    for study in abstract_results(store)["studies"]:
        review = study["review"] or {}
        settled = review.get("reviewed") and not review.get("flagged")
        found[study["study_id"]] = {
            "mind": None if settled else _ABSTRACT_MIND.get(study["verdict"]),
            "changed": study["changed"], "note": review.get("note") if review.get("flagged") else None}
    return found


def _study_facts(store: Path) -> dict[str, dict]:
    """By study: its design as recorded, for the reader's summary of a question."""
    facts = {}
    for path in sorted((store / "studies").glob("s_*.json")):
        try:
            study = shared_node(path)
        except (OSError, ValueError):
            continue
        facts[study.study_id] = {"class": study.study_class, "design": study.study_design}
    return facts


def _project_name(store: Path) -> str:
    from living_evidence.tools.state.io import load_state, state_path
    try:
        return (load_state(store).project_name if state_path(store).exists() else None) or store.name
    except (OSError, ValueError):
        return store.name


def _steps() -> list[list[str]]:
    """The app's pages behind the dashboard, for its Workflow menu."""
    from living_evidence.tools.step_names import step_title
    return [["", "Project"], ["/protocol", "Protocol"], ["/step/find", "Find & screen"],
            ["/step/fulltext", "Full text"], ["/step/extract", "Extract"],
            *[[f"/step/{key}", step_title(key)] for key in ("fidelity", "code", "label", "synthesize")],
            ["/step/dashboard", "Dashboard"], ["/step/refresh", "Refresh"], ["/saved", "Back up & share"]]


def _active_claims(store: Path) -> list:
    claims = []
    for path in active_claim_paths(store):
        try:
            claims.append(read_node(path))
        except Exception:
            continue
    return claims


def _synthesis_staleness(store: Path, synthesis: dict | None = None) -> list[str] | None:
    """What the synthesis was built from that has changed since: findings, codes,
    labels or the grouping rules. None when it is current or absent. A synthesis records the
    content it was built from; one made before that is judged by file times."""
    recorded = (synthesis or {}).get("inputs")
    if isinstance(recorded, dict):
        from living_evidence.tools.synthesis.synthesize import input_fingerprints
        now = input_fingerprints(store)
        changed = [name for name in ("findings", "codes", "labels", "rules", "decisions")
                   if recorded.get(name) != now.get(name)]
        return changed or None
    try:
        built = (store / "synthesis" / "synthesis.json").stat().st_mtime
    except OSError:
        return None
    from living_evidence.tools.claims.curation import active_claim_paths
    sources = (("findings", active_claim_paths(store)),
               ("codes", (store / "standard_codes").glob("*.json")),
               ("labels", (store / "estimate_labels").rglob("*.json")))
    newer = []
    for name, paths in sources:
        for path in paths:
            try:
                if path.stat().st_mtime > built:
                    newer.append(name)
                    break
            except OSError:
                continue
    return newer or None


def assemble_payload(store_dir, *, claim_nodes=None) -> dict:
    store = Path(store_dir)
    claim_nodes = _active_claims(store) if claim_nodes is None else claim_nodes
    mismatch = _load_json(store / "mismatch" / "map.json")
    fidelity = _load_json(store / "fidelity" / "map.json")
    synthesis_status = _load_json(store / "formal-synthesis-status.json") or {}
    # The synthesis step's output. When it exists the page shows the synthesis
    # view in place of the older comparison and question tabs.
    synthesis = _load_json(store / "synthesis" / "synthesis.json")
    questions = _questions(store, claim_nodes=claim_nodes)
    claims = _claims(store, claim_nodes=claim_nodes)
    labels = _study_labels(store)
    if mismatch is not None and fidelity is not None:
        _join_headlines(mismatch, fidelity)        # cross-study headline join
    eligible_from_clusters = {
        question_id
        for cluster in (mismatch or {}).get("clusters", [])
        for question_id in (cluster.get("question_ids") or [])
    }
    comparison_clusters = [
        cluster for cluster in (mismatch or {}).get("clusters", [])
        if cluster.get("comparison")
    ]
    empty_comparison_clusters = (
        len((mismatch or {}).get("clusters", [])) - len(comparison_clusters)
    )
    excluded_rows = (mismatch or {}).get("excluded_questions", [])
    counts = {
        "claims": len(claims),
        "questions": len(questions),
        "clusters": len(comparison_clusters),
        "empty_comparison_clusters": empty_comparison_clusters,
        "pairs": len((mismatch or {}).get("pairs", [])),
        "eligible_questions": int((mismatch or {}).get(
            "eligible_questions") or len(eligible_from_clusters)),
        "excluded_questions": (
            len(excluded_rows) if isinstance(excluded_rows, list)
            else int(excluded_rows or 0)
        ),
    }
    if synthesis is not None:
        synthesis_counts = synthesis.get("counts") or {}
        counts["synthesis_questions"] = int(synthesis_counts.get("questions") or 0)
        counts["synthesis_multi_study_questions"] = int(
            synthesis_counts.get("multi_study_questions") or 0)
    from living_evidence.tools.extract.results import two_values
    from living_evidence.tools.fidelity.results import study_flags
    from living_evidence.tools.sources.first_authors import read_first_authors
    return {
        "store": store.name,
        "project_name": _project_name(store),
        "steps": _steps(),
        "study_facts": _study_facts(store),
        "abstract_checks": _abstract_checks(store),
        "networks": {row["study_id"]: data_networks(row.get("data_source"))
                     for question in (synthesis or {}).get("questions") or []
                     for row in question.get("studies") or []},
        "study_flags": study_flags(store),         # only studies a person flagged
        "two_values": two_values(store, claim_nodes),   # results the paper prints with two values
        "generated_label": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "mismatch": mismatch or {"pairs": [], "clusters": [], "threshold": None},
        "questions": questions,
        "claims": claims,
        "study_labels": labels,
        "first_authors": read_first_authors(store),       # by PMID
        "counts": counts,
        "present": {"mismatch": mismatch is not None, "synthesis": synthesis is not None},
        "synthesis_status": synthesis_status,
        "synthesis": synthesis,
        "analysis_names": _analysis_names(synthesis, claim_nodes),
        "synthesis_stale": (_synthesis_staleness(store, synthesis)
                            if synthesis is not None else None),
    }


_HEADLINE_CONCERN = {"overclaim", "unsupported", "caveat_omitted"}


def _join_headlines(mismatch: dict, fidelity: dict) -> None:
    """Cross-study headline-vs-headline join (ties A2 fidelity into A1 clusters).

    For every cluster, attach each contributing study's headline-fidelity verdict
    and a per-cluster `headline` summary so the dashboard can show, for studies
    answering the SAME question, how their headlines compare — and flag the
    high-value case where the full-text findings agree but a headline oversells.
    Mutates the cluster dicts in place. Fail-soft: no fidelity -> no-op.
    """
    by_study = {s.get("study_id"): s.get("verdict")
                for s in (fidelity or {}).get("studies", [])}
    if not by_study:
        return
    for cl in mismatch.get("clusters", []):
        sids = []
        for r in cl.get("comparison", []):
            sid = r.get("study_id")
            if sid and sid not in sids:
                sids.append(sid)
        verdicts = {sid: by_study.get(sid) for sid in sids}
        judged = [v for v in verdicts.values() if v and v != "unjudged"]
        counts = {}
        for v in judged:
            counts[v] = counts.get(v, 0) + 1
        concern = [sid for sid, v in verdicts.items() if v in _HEADLINE_CONCERN]
        agree = (cl.get("agreement") or {}).get("verdict")
        cl["headline"] = {
            "by_study": verdicts,
            "verdicts": counts,
            # headlines diverge: >1 distinct judged verdict across the cluster
            "divergent": len(set(judged)) > 1,
            # the money signal: full-text concordant, yet a headline oversells
            "overclaim_on_concordant": bool(agree == "concordant" and concern),
            "concern_studies": concern,
        }


def build_dashboard(store_dir, out_path=None) -> dict:
    store = Path(store_dir)
    payload = assemble_payload(store)
    template = _TEMPLATE.read_text(encoding="utf-8")
    # Escape "</" so a store string containing "</script>" cannot break out of the
    # <script type="application/json"> data island (stored-XSS guard). "<\/" is
    # valid JSON and not seen by the HTML parser as a tag. Same guard as
    # tools/review/generate.py.
    blob = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    # The page is one file, so the logo goes inside it. The data goes in last: text
    # from the store must never be taken for one of these markers.
    html = (template.replace("__LOGO_WORDMARK__", svg_data_uri("logo-wordmark.svg"))
            .replace("__FAVICON__", svg_data_uri("favicon.svg"))
            .replace("__DATA__", blob))
    out = Path(out_path) if out_path else (store / "dashboard.html")
    out.write_text(html, encoding="utf-8")
    from living_evidence.tools.state.io import load_state, save_state, state_path
    if out.resolve() == (store / "dashboard.html").resolve() and state_path(store).exists():
        state = load_state(store)
        # With a synthesis, the page reflects coding and synthesis (recorded as
        # the normalize and aggregate phases); the distance stage no longer feeds it.
        required = (("find", "extract", "normalize", "aggregate")
                    if payload["present"]["synthesis"]
                    else ("find", "extract", "normalize", "aggregate", "mismatch"))
        if state.protocol and all(state.phases.get(name) and
                state.phases[name].status.value == "done" for name in required):
            state.dashboard_protocol_version = state.protocol.version
            save_state(state, store)
    # The distance tab is hidden in this release.
    tabs = (["overview", "synthesis"] if payload["present"]["synthesis"]
            else ["overview", "comparisons", "questions"])
    result = {"path": str(out), "tabs": tabs, "counts": payload["counts"]}
    if payload["synthesis_stale"]:
        result["synthesis_stale"] = payload["synthesis_stale"]
    if payload["synthesis_status"].get("incomplete"):
        result["watermark"] = payload["synthesis_status"].get("watermark")
        result["normalization_exclusions"] = payload["synthesis_status"].get(
            "normalization_not_ready_claims", 0)
    return result
