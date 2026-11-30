"""Compare the P/I/C/O wording of pipeline claims with the gold standard, for claims whose numbers already match.

usage: python3 label_judge.py <results_dir>

Reads gold_vs_pipeline.csv (from gold_compare.py), asks one model per paired claim how the
pipeline's population / intervention / comparator / outcome relate to the human annotation,
and writes label_judgement.csv. Uses the OpenRouter client of the normalizer pilot (key from
config.json; cached, so reruns are free).
"""
import csv
import os
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(os.path.dirname(os.path.abspath(__file__))).parent / "normalizer-pilot"))
from llm_client import Client  # noqa: E402

MODEL = "openai/gpt-6-luna"
PROMPT_VERSION = "label-judge-v1"
FACETS = ("population", "intervention", "comparator", "outcome")
SYSTEM = """You compare two descriptions of the same numeric finding from one paper. GOLD was written by a human annotator, PIPELINE by an extraction system. Their numbers already match, so they are meant to describe the same result.

For each facet (population, intervention, comparator, outcome) say how PIPELINE relates to GOLD:
- "same": same meaning, wording may differ. Abbreviations, code lists and data-source details in GOLD do not matter.
- "less_specific": PIPELINE is vaguer or drops information that GOLD gives and that is needed to know what was compared, e.g. "control group" or "non-users" without saying of what, or a population without its disease.
- "more_specific": PIPELINE adds detail that GOLD does not have.
- "different": they describe different things: another drug or drug class, another outcome, another group, or a reversed comparison.

GOLD may name a subgroup (e.g. "Female", "BMI 30-39"). Set "subgroup_captured" to true if that subgroup is visible anywhere in PIPELINE (population, analysis population or outcome), false if it is missing, null if GOLD has no subgroup.

Return only JSON:
{"population": "...", "intervention": "...", "comparator": "...", "outcome": "...", "subgroup_captured": true|false|null, "note": "<at most 20 words on the most important difference, or empty>"}"""


def main():
    res = Path(sys.argv[1])
    rows = [r for r in csv.DictReader(open(res / "gold_vs_pipeline.csv", encoding="utf-8-sig")) if r.get("pipe_claim_id")]
    client = Client(Path.home() / "living-evidence-work/pilot/extraction_qa_cache.jsonl")

    def user(r):
        return ("GOLD\n- population: {population}\n- subgroup: {subgroup}\n- intervention: {intervention}\n- comparator: {comparator}\n"
                "- outcome: {outcome}\n- follow-up: {window}\n\nPIPELINE\n- population: {pipe_population}\n"
                "- analysis population: {pipe_analysis_population}\n- intervention: {pipe_intervention}\n"
                "- comparator: {pipe_comparator}\n- outcome: {pipe_outcome}\n- time frame: {pipe_time_frame}\n").format(
                    **{k: (v or "").replace("\n", " ")[:400] for k, v in r.items()})

    def work(r):
        return r, client.ask_json(MODEL, SYSTEM, user(r), PROMPT_VERSION, max_tokens=400)

    out, stat = [], {f: Counter() for f in FACETS}
    sub = Counter()
    with ThreadPoolExecutor(max_workers=12) as ex:
        for r, resp in ex.map(work, rows):
            j = resp.get("json") if resp.get("ok") else {}
            j = j if isinstance(j, dict) else {}
            rec = {k: r[k] for k in ("file", "sheet", "claim_no", "pmid", "status", "pipe_claim_id")}
            for f in FACETS:
                rec[f] = str(j.get(f) or "error")
                stat[f][rec[f]] += 1
            rec["subgroup_captured"] = j.get("subgroup_captured")
            sub[str(j.get("subgroup_captured"))] += 1
            rec["note"] = j.get("note") or ""
            for f in FACETS:
                rec["gold_" + f] = r[f]
                rec["pipe_" + f] = r["pipe_" + f]
            rec["gold_subgroup"], rec["pipe_analysis_population"] = r["subgroup"], r["pipe_analysis_population"]
            out.append(rec)
    with open(res / "label_judgement.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0].keys()))
        w.writeheader(); w.writerows(out)
    print(f"paired claims judged: {len(out)}; new calls {client.calls}, cost ${client.spent:.4f}")
    for f in FACETS:
        print(f"  {f:13s}", dict(stat[f].most_common()))
    print("  subgroup_captured", dict(sub))


if __name__ == "__main__":
    main()
