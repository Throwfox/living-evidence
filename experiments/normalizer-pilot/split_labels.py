"""Step A of the new normalizer: split each PICO label into core concept + qualifiers.

usage: python3 -I split_labels.py <payload_dir> <out_dir> [--per-facet N | --all] [--models m1,m2]

Reads distinct labels from the bundle's curated claims, asks each model once
per (facet, label), caches every reply, and writes split_results.jsonl.
"""
import argparse
import json
import os
import random
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from llm_client import Client  # noqa: E402

PROMPT_VERSION = "split-v1"
FACETS = ("population", "intervention", "comparator", "outcome")

SYSTEM = """You prepare study-field labels for coding against standard vocabularies (SNOMED CT for conditions and outcomes, RxNorm/ATC for drugs). The labels come from observational studies of GLP-1 receptor agonists and cancer.

Given a FACET (population, intervention, comparator or outcome) and a verbatim LABEL, separate the core clinical concept from everything else.

Return ONLY one JSON object, nothing before or after it:
{"core_terms": [...], "concept_type": "...", "negated": false, "qualifiers": {...}, "note": ""}

core_terms: 1-3 short standard-style English terms naming the concept(s) to code, lower case. Examples: "type 2 diabetes mellitus", "obesity", "malignant neoplasm of thyroid gland", "hepatocellular carcinoma", "death", "acute pancreatitis", "glucagon-like peptide-1 receptor agonist", "semaglutide", "dipeptidyl peptidase 4 inhibitor", "insulin", "bariatric surgery". Use the most specific concept the label states; never add specificity the label does not state.

concept_type: one of condition, drug, drug_class, procedure, non_use, placebo, usual_care, composite, unspecified.
- non_use: the arm is defined by NOT receiving a drug ("non-users of GLP-1RA", "no tirzepatide use", "never used"). Put that drug in core_terms and set negated=true.
- composite: a named group of several outcomes or drugs that must stay together ("obesity-associated cancers", "MACE", "insulin and/or metformin"). core_terms = the group name; list members in qualifiers.members if the label names them.
- unspecified: the label states no clinical concept (e.g. a population described only as "GLP-1 RA initiators" or "matched cohort").

qualifiers: everything that is not the concept, using only these keys and leaving out empty ones: time_window (e.g. "5 years", "1-year lag"), analysis (e.g. "ITT", "as-treated", "propensity score matched", "unadjusted"), subgroup (e.g. "female", "age >=65", "BMI 30-40"), population_detail (e.g. "new users", "without prior cancer", "Denmark", "commercially insured"), dose_or_duration (e.g. ">=12 months use"), members (list).

Facet rules:
- population: the core concept is the defining disease or condition of the cohort (type 2 diabetes mellitus; obesity; a cancer diagnosis if the cohort is cancer patients). Drug use that defines the cohort goes to qualifiers.population_detail.
- intervention / comparator: the core concept is the active ingredient(s) or drug class, or the procedure. "initiation", "use", "users", "treatment" are not concepts.
- outcome: "cancer incidence" or "any cancer" -> "malignant neoplastic disease"; all-cause mortality -> "death"; cause-specific death -> "death from <cause>". Incidence/risk/cumulative incidence wording is not part of the concept.
Never output codes or identifiers."""


def user_msg(facet, label):
    return f"FACET: {facet}\nLABEL: {label}\nReturn the JSON object."


def load_labels(payload):
    labels = defaultdict(dict)  # facet -> casefold -> original
    for f in Path(payload, "curated_claims").glob("*.json"):
        c = json.loads(f.read_text(encoding="utf-8"))
        for facet in FACETS:
            lab = ((c.get(facet) or {}).get("label") or "").strip()
            if lab:
                labels[facet].setdefault(lab.casefold(), lab)
    return {f: sorted(v.values()) for f, v in labels.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("payload")
    ap.add_argument("out_dir")
    ap.add_argument("--per-facet", type=int, default=10)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--models", default="openai/gpt-6-luna,anthropic/claude-haiku-5.5")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()

    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    client = Client(out / "llm_cache.jsonl")
    labels = load_labels(a.payload)
    random.seed(17)
    todo = []
    for facet in FACETS:
        pool = labels.get(facet, [])
        chosen = pool if a.all else random.sample(pool, min(a.per_facet, len(pool)))
        todo += [(facet, lab) for lab in chosen]
    models = a.models.split(",")
    jobs = [(facet, lab, m) for facet, lab in todo for m in models]
    print(f"labels: {len(todo)}  calls: {len(jobs)}  models: {models}")

    def work(job):
        facet, lab, m = job
        return job, client.ask_json(m, SYSTEM, user_msg(facet, lab), PROMPT_VERSION, max_tokens=1200)

    results = defaultdict(dict)
    failures = 0
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for (facet, lab, m), res in ex.map(work, jobs):
            results[(facet, lab)][m] = res
            failures += 0 if res.get("ok") else 1
    with (out / "split_results.jsonl").open("w", encoding="utf-8") as fh:
        for (facet, lab), bym in results.items():
            fh.write(json.dumps({"facet": facet, "label": lab,
                                 "by_model": {m: (r.get("json") if r.get("ok") else {"error": r.get("error")})
                                              for m, r in bym.items()}}, ensure_ascii=False) + "\n")
    print(f"done: new calls {client.calls}, failures {failures}, cost this run ${client.spent:.4f}")


if __name__ == "__main__":
    main()
