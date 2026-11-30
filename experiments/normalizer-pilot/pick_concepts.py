"""Steps B-C of the new normalizer: retrieve candidates, two models pick, judge on disagreement.

usage: python3 -I pick_concepts.py <split_results.jsonl> <vocab.sqlite> <out_dir>
"""
import json
import os
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from llm_client import Client  # noqa: E402
from retrieve import Retriever  # noqa: E402

PROMPT_VERSION = "pick-v1"
REVIEWERS = ["openai/gpt-6-luna", "anthropic/claude-haiku-5.5"]
JUDGE = "openai/gpt-6.1-terra"

SYSTEM = """You map one study-field label to concepts from a standard vocabulary (OMOP: SNOMED CT for conditions, outcomes and procedures; RxNorm ingredients and WHO ATC classes for drugs).
You get the facet, the verbatim label, the core concept(s) already extracted from it, and numbered candidate concepts retrieved from the vocabulary. Choose the candidate(s) that represent the core concept.

Rules:
- Choose only from the candidates, by their id. Never invent identifiers.
- Match the level of detail the label states: not more specific than the label supports, and not broader when an exact match exists.
- Drug classes: choose the WHO ATC class (e.g. "Glucagon-like peptide-1 (GLP-1) analogues"). Single drugs: choose the RxNorm ingredient. Never choose an endogenous substance (e.g. "GLUCAGON-LIKE PEPTIDE 1") for a drug class.
- Non-use arm: choose the concept of the drug or class that was NOT used; the negation is recorded separately.
- If the label names several concepts that must stay together, choose each of them.
- If no candidate fits, return an empty list and none_fits=true.
Return ONLY one JSON object: {"concept_ids": [<id>, ...], "none_fits": false, "confidence": <0-1>, "reason": "<at most 12 words>"}"""

JUDGE_SYSTEM = SYSTEM + """
Two reviewers disagreed. Their choices are shown. Decide the correct answer yourself using the same rules; you may agree with either reviewer or choose differently from the candidates."""


def merged_split(rec):
    outs = [v for v in rec["by_model"].values() if isinstance(v, dict) and "error" not in v]
    terms, types, neg = [], Counter(), False
    for o in outs:
        for t in o.get("core_terms") or []:
            if t.lower() not in terms:
                terms.append(t.lower())
        types[o.get("concept_type")] += 1
        neg |= bool(o.get("negated"))
    ctype = types.most_common(1)[0][0] if types else "unspecified"
    return terms, ctype, neg


def render(facet, label, terms, ctype, neg, cands):
    lines = [f"FACET: {facet}", f"LABEL: {label}",
             f"CORE: {'; '.join(terms)} (concept_type {ctype}{', negated' if neg else ''})", "CANDIDATES:"]
    for c in cands:
        par = f" | parents: {'; '.join(c['parents'])}" if c["parents"] else ""
        lines.append(f"- id={c['concept_id']} | {c['vocab']} {c['code']} | {c['name']} | {c['class']}{par}")
    return "\n".join(lines)


def norm_ids(res, allowed):
    if not res.get("ok"):
        return None
    ids = res["json"].get("concept_ids") or []
    try:
        ids = sorted({int(x) for x in ids})
    except (TypeError, ValueError):
        return None
    return ids if all(i in allowed for i in ids) else None


def main():
    split_path, db_path, out_dir = sys.argv[1:4]
    out = Path(out_dir)
    client = Client(out / "llm_cache.jsonl")
    retr = Retriever(db_path)
    recs = [json.loads(l) for l in open(split_path, encoding="utf-8")]

    items = []
    for r in recs:
        terms, ctype, neg = merged_split(r)
        if ctype == "unspecified" or not terms:
            items.append({**r, "terms": terms, "ctype": ctype, "neg": neg, "cands": [], "final": [], "status": "unspecified"})
            continue
        cands, seen = [], set()
        for t in terms:
            for c in retr.candidates(t, r["facet"], ctype, k=8):
                if c["concept_id"] not in seen:
                    seen.add(c["concept_id"]); cands.append(c)
        items.append({**r, "terms": terms, "ctype": ctype, "neg": neg, "cands": cands[:16]})

    def review(it):
        if it.get("status") == "unspecified":
            return it
        allowed = {c["concept_id"] for c in it["cands"]}
        user = render(it["facet"], it["label"], it["terms"], it["ctype"], it["neg"], it["cands"])
        picks = {m: norm_ids(client.ask_json(m, SYSTEM, user, PROMPT_VERSION, max_tokens=1200), allowed) for m in REVIEWERS}
        it["picks"] = picks
        a, b = picks[REVIEWERS[0]], picks[REVIEWERS[1]]
        if a is not None and a == b:
            it["final"], it["status"] = a, ("agreed" if a else "agreed_none")
            return it
        juser = user + "\n" + "\n".join(f"Reviewer {i+1} chose: {picks[m]}" for i, m in enumerate(REVIEWERS))
        j = norm_ids(client.ask_json(JUDGE, JUDGE_SYSTEM, juser, PROMPT_VERSION, max_tokens=1500), allowed)
        it["final"], it["status"] = (j or []), ("judged" if j is not None else "judge_failed")
        return it

    with ThreadPoolExecutor(max_workers=int(os.environ.get('PICK_WORKERS', '12'))) as ex:
        items = list(ex.map(review, items))

    names = {}
    for it in items:
        for c in it.get("cands", []):
            names[c["concept_id"]] = f"{c['vocab']} {c['code']} {c['name']}"
    with (out / "pick_results.jsonl").open("w", encoding="utf-8") as fh:
        for it in items:
            fh.write(json.dumps({k: it.get(k) for k in ("facet", "label", "ctx_key", "inferred", "terms", "ctype", "neg", "picks", "final", "status")},
                                ensure_ascii=False) + "\n")
    print("status:", dict(Counter(it["status"] for it in items)))
    for it in (items if len(items) <= 60 else []):
        fin = "; ".join(names.get(i, str(i)) for i in it["final"]) or "—"
        print(f"[{it['facet'][:4]}] {it['label'][:60]:60s} {it['status']:12s} -> {'NOT ' if it['neg'] else ''}{fin[:80]}")
    print(f"new calls {client.calls}, cost this run ${client.spent:.4f}")


if __name__ == "__main__":
    main()
