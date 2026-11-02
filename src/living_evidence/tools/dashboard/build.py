"""Build the self-contained static dashboard.html from a store.

NO model involvement: read the store + the mismatch/fidelity artifacts,
assemble a JSON payload, splice it into the committed template's __DATA__ token.
Fail-soft: a missing artifact disables its tab (present=false), never raises.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from living_evidence.tools.schema.mdio import read_node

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


def _questions(store: Path) -> list:
    qdir = store / "canonical_question"
    cdir = store / "claims"
    claim_study = {}
    for cf in sorted(cdir.glob("c_*.json")):
        try:
            c = read_node(cf)
        except Exception:
            continue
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


def _claims(store: Path) -> list:
    """Per-claim data the dashboard needs for the role filter -- one entry
    per claim, tagged with its (derived, not persisted) analysis role."""
    from living_evidence.tools.claims.role import claim_role
    question_of = _claim_question_map(store)
    out = []
    for cf in sorted((store / "claims").glob("c_*.json")):
        try:
            c = read_node(cf)
        except Exception:
            continue
        out.append({
            "claim_id": c.claim_id, "study_id": c.study_id,
            "claim_family_id": c.claim_family_id,
            "estimand_id": c.estimand_id, "estimate_id": c.estimate_id,
            "question_id": question_of.get(c.claim_id),
            "role": claim_role(c), "finding_summary": _finding_summary(c.finding),
        })
    return out


def assemble_payload(store_dir) -> dict:
    store = Path(store_dir)
    mismatch = _load_json(store / "mismatch" / "map.json")
    fidelity = _load_json(store / "fidelity" / "map.json")
    synthesis_status = _load_json(store / "formal-synthesis-status.json") or {}
    questions = _questions(store)
    # Display labels only: preserve every key/code and the saved question label.
    from living_evidence.tools.normalize.vocab import Vocab
    dimensions = {"population":"populations", "intervention":"interventions",
                  "comparator":"comparators", "outcome":"outcomes"}
    term_labels = {field:{code:entry.label for code,entry in Vocab.load(dim).entries.items()}
                   for field,dim in dimensions.items()}
    overlay = _load_json(store / "_audit/terminology.json") or {}
    for entry in overlay.get("entries", {}).values():
        for field,dim in dimensions.items():
            if entry.get("dimension") == dim:
                term_labels[field][entry["code"]] = entry["label"]
    for question in questions:
        question["terms"] = {field:term_labels[field].get(question["key"].get(field),
                             question["key"].get(field) or "Not specified")
                             for field in dimensions}
    claims = _claims(store)
    labels = _study_labels(store)
    if mismatch is not None and fidelity is not None:
        _join_headlines(mismatch, fidelity)        # cross-study headline join
    counts = {
        "questions": len(questions),
        "clusters": len((mismatch or {}).get("clusters", [])),
        "pairs": len((mismatch or {}).get("pairs", [])),
        "fidelity_studies": len((fidelity or {}).get("studies", [])),
    }
    return {
        "store": store.name,
        "review_available": (store / f"review-{store.name}.html").exists(),
        "generated_label": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "mismatch": mismatch or {"pairs": [], "clusters": [], "threshold": None},
        "fidelity": fidelity or {"studies": [], "counts": {}},
        "questions": questions,
        "claims": claims,
        "study_labels": labels,
        "counts": counts,
        "present": {"mismatch": mismatch is not None, "fidelity": fidelity is not None},
        "synthesis_status": synthesis_status,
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
    html = template.replace("__DATA__", blob)
    out = Path(out_path) if out_path else (store / "dashboard.html")
    out.write_text(html, encoding="utf-8")
    from living_evidence.tools.state.io import load_state, save_state, state_path
    if out.resolve() == (store / "dashboard.html").resolve() and state_path(store).exists():
        state = load_state(store)
        required = ("find", "extract", "normalize", "aggregate", "mismatch", "fidelity")
        if state.protocol and all(state.phases.get(name) and
                state.phases[name].status.value == "done" for name in required):
            state.dashboard_protocol_version = state.protocol.version
            save_state(state, store)
    result = {"path": str(out), "tabs": ["clusters", "questions", "distance", "fidelity"],
              "counts": payload["counts"]}
    if payload["synthesis_status"].get("incomplete"):
        result["watermark"] = payload["synthesis_status"].get("watermark")
        result["normalization_exclusions"] = payload["synthesis_status"].get(
            "normalization_not_ready_claims", 0)
    return result
