"""Read-only presentation of saved fidelity assessments."""
import json
from urllib.parse import urlencode
from living_evidence.webapp.versioning import active_version

LABELS = {"unsupported":"Support not found in extracted claims", "overclaim":"Potential overstatement", "caveat_omitted":"Important limitation omitted", "supported":"Supported by extracted claims", "unjudged":"Not assessed"}

def fidelity_context(store, state, params):
    path = store / "fidelity/map.json"
    saved = json.loads(path.read_text()) if path.exists() else None
    phase = state.phases.get("fidelity")
    rows = []
    for original in (saved or {}).get("studies", []):
        row = dict(original)
        row["label"] = LABELS.get(row.get("verdict"), "Unrecognized recorded assessment")
        rows.append(row)
    counts = {key:sum(row.get("verdict") == key for row in rows) for key in LABELS}
    # Only a saved detailed artifact establishes study coverage. Ledger-only
    # summaries remain explicitly separate, with no invented per-study results.
    assessed = sum(counts[k] for k in LABELS if k != "unjudged")
    flagged = sum(counts[k] for k in ("unsupported", "overclaim", "caveat_omitted"))
    status = params.get("status", "all")
    if status not in {*LABELS,"flagged"}: status = "all"
    query = params.get("q", "").strip()[:300]
    order = {k:i for i,k in enumerate(LABELS)}
    rows.sort(key=lambda row:order.get(row.get("verdict"), 99))
    filtered = [row for row in rows if (status == "all" or row.get("verdict") == status or (status == "flagged" and row.get("verdict") in {"unsupported","overclaim","caveat_omitted"})) and (not query or query.casefold() in json.dumps(row, ensure_ascii=False).casefold())]
    pages = max(1, (len(filtered)+19)//20)
    try: page = max(1,min(pages,int(params.get("page",1))))
    except (ValueError,TypeError): page = 1
    def url(**changes):
        values = {"status":status,"q":query,"page":page}; values.update(changes)
        return "?" + urlencode(values)
    return {"fidelity_view":{"version":active_version(state, "fidelity"), "review_exists":(store / f"review-{store.name}.html").exists(), "exists":saved is not None,"rows":filtered[(page-1)*20:page*20],"recorded":len(rows),"assessed":assessed,"flagged":flagged,"counts":counts,"labels":LABELS,"status":status,"query":query,"page":page,"pages":pages,"matches":len(filtered),"url":url,"summary":(saved or {}).get("counts"),"ledger":dict(phase.counts) if phase else {},"run_at":phase.last_run if phase else None,"unknown":len(rows)-sum(counts.values())}}
