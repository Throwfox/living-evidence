"""Read-only browser for saved evidence comparisons."""
import json
from urllib.parse import urlencode
from living_evidence.tools.normalize.vocab import Vocab
from living_evidence.tools.mismatch.cluster import _direction_from_finding

LABELS = {"opposing": "Opposing effects", "mixed": "Mixed / unclear", "same": "Same direction", "single": "Single finding", "insufficient": "Insufficient information"}

def comparison_context(store, params):
    path = store / "mismatch/map.json"
    data = json.loads(path.read_text()) if path.exists() else {}
    questions = {p.stem: json.loads(p.read_text()) for p in (store / "canonical_question").glob("q_*.json")}
    terms = {}
    for field, dim in {"population":"populations", "intervention":"interventions", "comparator":"comparators", "outcome":"outcomes"}.items():
        terms[field] = {c:e.label for c,e in Vocab.load(dim).entries.items()}
    overlay = store / "_audit/terminology.json"
    if overlay.exists():
        dims = {"populations":"population", "interventions":"intervention", "comparators":"comparator", "outcomes":"outcome"}
        for e in json.loads(overlay.read_text()).get("entries", {}).values():
            if e.get("dimension") in dims:
                terms[dims[e["dimension"]]][e["code"]] = e["label"]
    groups = []
    counts = dict.fromkeys(LABELS, 0)
    for original in data.get("clusters", []):
        group = dict(original)
        rows = group.get("comparison", [])
        for row in rows:
            direction = _direction_from_finding(row.get("effect"), row.get("value"), row.get("ci"))
            row["interpretation"] = {"increase":"Increase", "decrease":"Decrease", "none":"At / includes null"}.get(direction, "Insufficient information")
        directions = group.get("agreement", {}).get("directions", {})
        if group.get("agreement", {}).get("verdict") == "conflicting": category = "opposing"
        elif len(rows) <= 1: category = "single" if rows else "insufficient"
        elif directions.get("unknown", 0) == len(rows): category = "insufficient"
        elif group.get("agreement", {}).get("verdict") == "concordant": category = "same"
        else: category = "mixed"
        group["category"] = category
        group["category_label"] = LABELS[category]
        topics = []
        for qid in group.get("question_ids", []):
            key = questions.get(qid, {}).get("key", {})
            labels = {f: terms[f].get(key.get(f), key.get(f) or "Not specified") for f in terms}
            topics.append({"id":qid, "label":f"{labels['intervention']} vs {labels['comparator']} → {labels['outcome']} in {labels['population']}"})
        group["topics"] = topics
        group["study_count"] = len({r["study_id"] for r in rows})
        group["claim_count"] = len({r["claim_id"] for r in rows})
        group["title"] = topics[0]["label"] if topics else "Research question unavailable"
        counts[category] += 1
        groups.append(group)
    groups.sort(key=lambda g: (g["category"] != "opposing", g["cluster_id"]))
    status = params.get("status", "all")
    if status not in LABELS: status = "all"
    query = params.get("q", "").strip()[:300]
    filtered = [g for g in groups if (status == "all" or g["category"] == status) and (not query or query.casefold() in json.dumps(g, ensure_ascii=False).casefold())]
    pages = max(1, (len(filtered)+19)//20)
    try: page = max(1, min(pages, int(params.get("page", 1))))
    except (ValueError, TypeError): page = 1
    def url(**updates):
        values = {"q":query,"status":status,"page":page}
        values.update(updates)
        return "?" + urlencode(values)
    formal_path = store / "formal-synthesis-status.json"
    formal = json.loads(formal_path.read_text()) if formal_path.exists() else {}
    return {"comparison": {"exists":bool(data), "incomplete": bool(formal.get("incomplete") or formal.get("override")), "groups":filtered[(page-1)*20:page*20], "total":len(groups), "counts":counts, "question_count":len({q for g in groups for q in g.get("question_ids",[])}), "pairs":len(data.get("pairs",[])), "threshold":data.get("threshold"), "status":status, "query":query, "matches":len(filtered), "page":page,"pages":pages,"url":url,"labels":LABELS}}
