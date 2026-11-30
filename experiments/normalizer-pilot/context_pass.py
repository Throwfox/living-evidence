"""Option 1: re-split unresolved labels with the same claim's context (other PICO labels + study title).

usage: python3 -I context_pass.py <payload_dir> <pick_results.jsonl> <out_dir>

Takes population / intervention / comparator labels that the label-only pass left
unresolved (unspecified, or no concept chosen), and asks both models again with
the other fields of the same finding and the study title. One call per
(facet, label, study, other-label) so different studies are never mixed.
Writes split_context.jsonl in the same format as split_results.jsonl, plus
ctx_key, for pick_concepts.py.
"""
import json
import os
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from llm_client import Client  # noqa: E402
from split_labels import SYSTEM  # noqa: E402

PROMPT_VERSION = "split-ctx-v1"
MODELS = ["openai/gpt-6-luna", "anthropic/claude-haiku-5.5"]
FACETS = ("population", "intervention", "comparator", "outcome")

SYSTEM_CTX = SYSTEM + """

CONTEXT lines give the other fields of the same finding and the study title. Use them ONLY to resolve what the label refers to: for example what a "control group" or "non-users" did not receive, or the disease of a cohort described only by its drug use. Do not copy a concept from another field unless the label refers to it. Add "inferred": true to the JSON when your answer depends on the context rather than on the label itself. If the context does not settle it either, keep concept_type "unspecified"."""


def other_facet(facet):
    return "comparator" if facet == "intervention" else "intervention"


def ctx_key(facet, label, study_id, claim):
    other = ((claim.get(other_facet(facet)) or {}).get("label") or "").strip().casefold()
    return f"{facet}|{label.strip().casefold()}|{study_id}|{other}"


def main():
    payload, pick_path, out_dir = sys.argv[1:4]
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    unresolved = set()
    for line in open(pick_path, encoding="utf-8"):
        r = json.loads(line)
        if r["facet"] in ("population", "intervention", "comparator") and not r.get("final"):
            unresolved.add((r["facet"], r["label"].casefold()))
    studies = {}
    for f in Path(payload, "studies").glob("*.json"):
        s = json.loads(f.read_text(encoding="utf-8"))
        studies[s["study_id"]] = s
    items = {}
    for f in Path(payload, "curated_claims").glob("*.json"):
        c = json.loads(f.read_text(encoding="utf-8"))
        for facet in ("population", "intervention", "comparator"):
            lab = ((c.get(facet) or {}).get("label") or "").strip()
            if not lab or (facet, lab.casefold()) not in unresolved:
                continue
            key = ctx_key(facet, lab, c["study_id"], c)
            if key in items:
                continue
            ctx = [f"- study title: {(studies.get(c['study_id'], {}).get('title') or '').strip()}"]
            for other in FACETS:
                if other != facet:
                    ol = ((c.get(other) or {}).get("label") or "").strip()
                    if ol:
                        ctx.append(f"- {other}: {ol}")
            items[key] = {"facet": facet, "label": lab, "ctx_key": key,
                          "user": f"FACET: {facet}\nLABEL: {lab}\nCONTEXT:\n" + "\n".join(ctx) + "\nReturn the JSON object."}
    print(f"unresolved labels: {len(unresolved)}; label-in-context items: {len(items)}")
    client = Client(out / "llm_cache.jsonl")
    jobs = [(k, m) for k in items for m in MODELS]

    def work(job):
        k, m = job
        return job, client.ask_json(m, SYSTEM_CTX, items[k]["user"], PROMPT_VERSION, max_tokens=1200)

    by = {k: {} for k in items}
    with ThreadPoolExecutor(max_workers=12) as ex:
        for (k, m), res in ex.map(work, jobs):
            by[k][m] = res.get("json") if res.get("ok") else {"error": res.get("error")}
    types = Counter()
    with (out / "split_context.jsonl").open("w", encoding="utf-8") as fh:
        for k, it in items.items():
            inferred = any(isinstance(v, dict) and v.get("inferred") for v in by[k].values())
            types[tuple(sorted(str(v.get("concept_type")) for v in by[k].values() if isinstance(v, dict)))] += 1
            fh.write(json.dumps({"facet": it["facet"], "label": it["label"], "ctx_key": k, "inferred": inferred,
                                 "by_model": by[k]}, ensure_ascii=False) + "\n")
    print("concept types after context:", types.most_common(8))
    print(f"new calls {client.calls}, cost ${client.spent:.4f}")


if __name__ == "__main__":
    main()
