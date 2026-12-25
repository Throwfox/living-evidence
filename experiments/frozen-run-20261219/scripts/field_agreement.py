"""Field-by-field agreement on the estimates whose numbers matched.

gold_match_strict.py pairs a gold estimate with a pipeline claim on the result
alone (measure, point estimate, both CI bounds). This script takes those pairs
and asks, for each one, whether the two records also mean the same thing in six
fields: population, intervention, comparator, outcome, subgroup, time window.

usage:
  python3 -I field_agreement.py --strict <folder written by gold_match_strict.py> --out <out_dir>
          [--go] [--max-cost 2] [--config <config.json with openrouter_api_key>]
          [--src <repo>/src] [--readers reference|all] [--sample 30] [--unblind-test]

Without --go nothing is sent: it counts the pairs and the calls.

How a field is rated. Two models read the two records independently and give one
verdict a field:

  same            same meaning (wording, abbreviations and detail may differ)
  compatible      no contradiction, one record is more specific than the other
  different       they mean different things
  pipeline_blank  the reader states it, the pipeline claim says nothing that covers it
  gold_blank      the reader left the field empty (not rated, not in the denominator)

Where the two models differ on a field, a third model decides that field. The
raters are not the models that did the extraction. These are model ratings: the
file field_agreement_to_review.csv lists every pair with a "different" or
"pipeline_blank" field and a random sample of the others, with empty columns for
a reviewer, so the ratings can be checked by people before they are reported.

A gold sheet's empty subgroup cell means "the whole cohort", so it is rated: a
pipeline claim that names a subgroup there is "different".
"""
import argparse
import csv
import json
import os
import random
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SRC = Path.home() / "living-evidence-work" / "extraction-v2" / "src"
DEFAULT_CONFIG = Path.home() / "living-evidence-work" / "frozen-run-20261218" / "config.json"

PROMPT_VERSION = "field-agreement-v1"
RATER_A = "openai/gpt-6-luna"
RATER_B = "anthropic/claude-haiku-5.5"
ADJUDICATOR = "openai/gpt-6.1-terra"

FIELDS = ("population", "intervention", "comparator", "outcome", "subgroup", "time_window")
VERDICTS = ("same", "compatible", "different", "pipeline_blank", "gold_blank")
# gold column, pipeline columns shown for it
GOLD_COLUMN = {"population": "population", "intervention": "intervention", "comparator": "comparator",
               "outcome": "outcome", "subgroup": "subgroup", "time_window": "window"}
BLANK = {"", "na", "n/a", "nr", "none", "no", "not reported", "not applicable", "-", "--"}
WHOLE_COHORT = "(none: the estimate is for the whole cohort)"

SYSTEM = (
    "Two records describe the same effect estimate from one paper: their numbers are identical. "
    "GOLD was written by a human reader, PIPELINE by an extraction program. For each of six fields "
    "say whether the two records mean the same thing. Wording, abbreviations, word order and the "
    "amount of detail differ between them; judge the meaning, not the words.\n"
    "What each field is:\n"
    "- population: who was studied, i.e. the disease or condition that defines the cohort. A "
    "restriction to a stratum (sex, age band and so on) is rated under subgroup, not here.\n"
    "- intervention: what the exposed group received.\n"
    "- comparator: what the comparison group received or did not receive.\n"
    "- outcome: the event or measure.\n"
    "- subgroup: the stratum or analysis set this one estimate is for (sex, age band, BMI band, one "
    "drug within the class, a time-stratified or sensitivity analysis set), or the whole cohort. "
    "PIPELINE may say it in analysis_population, population, intervention or outcome: use all of "
    "them. \"Propensity-matched cohort\" with no stratum is the whole cohort.\n"
    "- time_window: the follow-up window or time point. PIPELINE may say it in time_frame or in "
    "the outcome.\n"
    "Verdicts:\n"
    "- \"same\": same meaning.\n"
    "- \"compatible\": no contradiction, but one record is more specific or states something the "
    "other leaves out. In \"note\" say which: \"gold more specific\" or \"pipeline more specific\".\n"
    "- \"different\": they mean different things: another condition, drug, comparison group, "
    "event, stratum or time window.\n"
    "- \"pipeline_blank\": GOLD states it and nothing in PIPELINE covers it.\n"
    "- \"gold_blank\": GOLD gives nothing for this field.\n"
    "Respond with ONLY a JSON object with the six keys population, intervention, comparator, "
    "outcome, subgroup, time_window, each {\"verdict\": \"...\", \"note\": \"...\"}. Keep a note "
    "under 20 words and leave it empty for \"same\"."
)
ADJUDICATE = (
    "\n\nTwo raters have rated these records and differ on the fields listed under RATERS. Decide "
    "those fields only. Respond with ONLY a JSON object whose keys are those fields, each "
    "{\"verdict\": \"...\", \"note\": \"...\"}."
)


# ---------- the pairs ----------

def blank(value):
    return (value or "").strip().lower() in BLANK


def load_pairs(strict_dir, readers="reference"):
    """The matched pairs of a strict results folder, and the set it was scored on."""
    strict_dir = Path(strict_dir)
    summary = json.loads((strict_dir / "strict_summary.json").read_text(encoding="utf-8"))
    reference = {(p["paper"], p["reader"]) for p in summary.get("papers", []) if p.get("reference")}
    pairs = []
    with open(strict_dir / "strict_gold_estimates.csv", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["status"] != "strict":
                continue
            if readers == "reference" and (row["paper"], row["reader"]) not in reference:
                continue
            pairs.append(row)
    return pairs, summary.get("set")


def pair_id(row):
    return "|".join((row["paper"], row["reader"], row["claim_no"], row.get("part") or "", row["pipe_claim_id"]))


def estimate_text(row):
    interval = f" ({row['lo_s']} to {row['hi_s']})" if row.get("lo_s") else ""
    return f"{row.get('measure') or ''} {row.get('value_s') or ''}{interval}".strip()


def gold_value(row, field):
    value = (row.get(GOLD_COLUMN[field]) or "").strip()
    if field == "subgroup" and blank(value):
        return WHOLE_COHORT
    return value


def preset(row):
    """Fields that need no rating: the reader left them empty."""
    return {f: "gold_blank" for f in FIELDS if f != "subgroup" and blank(row.get(GOLD_COLUMN[f]))}


def user_prompt(row):
    def show(value):
        return (value or "").strip() or "(blank)"
    return (
        f"ESTIMATE: {estimate_text(row)}\n"
        "GOLD\n"
        f"  population: {show(gold_value(row, 'population'))}\n"
        f"  subgroup: {show(gold_value(row, 'subgroup'))}\n"
        f"  intervention: {show(gold_value(row, 'intervention'))}\n"
        f"  comparator: {show(gold_value(row, 'comparator'))}\n"
        f"  outcome: {show(gold_value(row, 'outcome'))}\n"
        f"  follow-up window: {show(gold_value(row, 'time_window'))}\n"
        f"  analysis role (context only): {show(row.get('role'))}\n"
        "PIPELINE\n"
        f"  population: {show(row.get('pipe_population'))}\n"
        f"  analysis_population: {show(row.get('pipe_analysis_population'))}\n"
        f"  intervention: {show(row.get('pipe_intervention'))}\n"
        f"  comparator: {show(row.get('pipe_comparator'))}\n"
        f"  outcome: {show(row.get('pipe_outcome'))}\n"
        f"  time_frame: {show(row.get('pipe_time_frame'))}"
    )


# ---------- reading the answers ----------

def read_rating(answer, fields=FIELDS):
    """{field: (verdict, note)} from a model's JSON; a field it did not rate validly is absent."""
    out = {}
    if not isinstance(answer, dict):
        return out
    for field in fields:
        item = answer.get(field)
        if isinstance(item, str):
            item = {"verdict": item}
        if not isinstance(item, dict):
            continue
        verdict = str(item.get("verdict") or "").strip().lower().replace(" ", "_")
        if verdict in VERDICTS:
            out[field] = (verdict, str(item.get("note") or "").strip())
    return out


def combine(row, rating_a, rating_b, decided=None):
    """One final verdict a field, and how it was reached."""
    fixed, decided = preset(row), decided or {}
    final = {}
    for field in FIELDS:
        a, b = rating_a.get(field), rating_b.get(field)
        if field in fixed:
            final[field] = {"final": fixed[field], "how": "reader left it empty", "note": ""}
        elif a and b and a[0] == b[0]:
            final[field] = {"final": a[0], "how": "both raters", "note": a[1] or b[1]}
        elif field in decided:
            final[field] = {"final": decided[field][0], "how": "third model", "note": decided[field][1]}
        elif a and b:
            final[field] = {"final": "unrated", "how": "raters differ, not decided", "note": f"{a[0]} / {b[0]}"}
        elif a or b:
            one = a or b
            final[field] = {"final": one[0], "how": "one rater only", "note": one[1]}
        else:
            final[field] = {"final": "unrated", "how": "no valid rating", "note": ""}
        final[field]["a"], final[field]["b"] = (a[0] if a else ""), (b[0] if b else "")
    return final


def open_fields(row, rating_a, rating_b):
    """Fields the two raters both rated and rated differently."""
    fixed = preset(row)
    return [f for f in FIELDS if f not in fixed and rating_a.get(f) and rating_b.get(f)
            and rating_a[f][0] != rating_b[f][0]]


def adjudication_prompt(row, rating_a, rating_b, fields):
    lines = [user_prompt(row), "RATERS"]
    for field in fields:
        a, b = rating_a[field], rating_b[field]
        lines.append(f"  {field}: rater 1 = {a[0]}" + (f" ({a[1]})" if a[1] else "")
                     + f"; rater 2 = {b[0]}" + (f" ({b[1]})" if b[1] else ""))
    return "\n".join(lines)


# ---------- the numbers ----------

def summarise(results):
    """results: list of (row, final) -> counts and shares a field, pooled and by paper."""
    def table(items):
        out = {}
        for field in FIELDS:
            counts = Counter(final[field]["final"] for _row, final in items)
            rated = sum(counts[v] for v in ("same", "compatible", "different", "pipeline_blank"))
            both = [(final[field]["a"], final[field]["b"]) for _row, final in items
                    if final[field]["a"] and final[field]["b"] and final[field]["final"] != "gold_blank"]
            out[field] = {
                "rated": rated, **{v: counts[v] for v in ("same", "compatible", "different", "pipeline_blank")},
                "gold_blank": counts["gold_blank"], "unrated": counts["unrated"],
                "same_share": round(counts["same"] / rated, 3) if rated else None,
                "same_or_compatible_share": round((counts["same"] + counts["compatible"]) / rated, 3) if rated else None,
                "raters_gave_the_same_verdict_share": (round(sum(a == b for a, b in both) / len(both), 3)
                                                       if both else None),
                "decided_by_third_model": sum(1 for _row, final in items if final[field]["how"] == "third model"),
            }
        problem = sum(1 for _row, final in items
                      if any(final[f]["final"] in ("different", "pipeline_blank") for f in FIELDS))
        out["pairs"] = len(items)
        out["pairs_with_no_different_or_missing_field"] = len(items) - problem
        out["pairs_with_no_different_or_missing_field_share"] = (round((len(items) - problem) / len(items), 3)
                                                                 if items else None)
        return out
    papers = sorted({row["paper"] for row, _final in results})
    return {"pooled": table(results),
            "by_paper": {p: table([x for x in results if x[0]["paper"] == p]) for p in papers}}


def pct(x):
    return "  n/a" if x is None else f"{100 * x:4.0f}%"


def print_table(name, t):
    print(f"\n{name}: {t['pairs']} matched pairs; no field different or missing in "
          f"{t['pairs_with_no_different_or_missing_field']} ({pct(t['pairs_with_no_different_or_missing_field_share']).strip()})")
    print("  field         rated  same  compatible  different  pipeline blank | same  same or compatible | "
          "reader blank | raters agreed")
    for field in FIELDS:
        f = t[field]
        print(f"  {field:13s} {f['rated']:5d} {f['same']:5d} {f['compatible']:11d} {f['different']:10d} "
              f"{f['pipeline_blank']:15d} | {pct(f['same_share'])} {pct(f['same_or_compatible_share']):>19s} | "
              f"{f['gold_blank']:12d} | {pct(f['raters_gave_the_same_verdict_share']):>13s}")


# ---------- running ----------

class Spend:
    """Adds up what the provider reports for each answer; stops the run at the cap."""

    def __init__(self, cap):
        self.cap, self.total, self.unpriced = cap, 0.0, 0

    def add(self, answer):
        usage = answer.usage or {}
        if answer.cached:
            return
        if isinstance(usage.get("cost"), (int, float)):
            self.total += float(usage["cost"])
        else:
            self.unpriced += 1

    def over(self):
        return self.total >= self.cap


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--strict", required=True, help="folder written by gold_match_strict.py")
    ap.add_argument("--out", required=True)
    ap.add_argument("--go", action="store_true", help="send the pairs to the models (costs money)")
    ap.add_argument("--max-cost", type=float, default=2.0)
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    ap.add_argument("--src", default=str(DEFAULT_SRC))
    ap.add_argument("--readers", choices=("reference", "all"), default="reference")
    ap.add_argument("--sample", type=int, default=30, help="pairs without a problem field to add to the review file")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--unblind-test", action="store_true")
    args = ap.parse_args(argv)

    pairs, scored_set = load_pairs(args.strict, args.readers)
    if scored_set != "dev" and not args.unblind_test:
        raise SystemExit(f"this folder was scored on the {scored_set!r} set, which is locked; "
                         "only the dev set may be looked at before the final run (--unblind-test to override)")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"{len(pairs)} matched pairs ({args.readers} readers) from {args.strict}")
    print(f"raters: {RATER_A}, {RATER_B}; third model where they differ: {ADJUDICATOR}; prompt {PROMPT_VERSION}")
    if not args.go:
        print(f"dry run: {2 * len(pairs)} rating calls, then one call for each pair the raters differ on. "
              "Nothing was sent. Add --go to run.")
        return 0

    sys.path.insert(0, args.src)
    from living_evidence.agent.json_chat import JsonChat
    key = json.loads(Path(args.config).read_text(encoding="utf-8"))["openrouter_api_key"]
    chat = JsonChat(key, cache_path=out_dir / "answers_cache.jsonl")
    spend = Spend(args.max_cost)

    def rate(job):
        model, row = job
        if spend.over():
            return {}
        answer = chat.ask(model, SYSTEM, user_prompt(row), PROMPT_VERSION, max_tokens=900)
        spend.add(answer)
        return read_rating(answer.json) if answer.ok else {}

    jobs = [(model, row) for row in pairs for model in (RATER_A, RATER_B)]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        ratings = list(pool.map(rate, jobs))
    rated = [(row, ratings[2 * i], ratings[2 * i + 1]) for i, row in enumerate(pairs)]

    def decide(item):
        row, a, b = item
        fields = open_fields(row, a, b)
        if not fields or spend.over():
            return {}
        answer = chat.ask(ADJUDICATOR, SYSTEM + ADJUDICATE, adjudication_prompt(row, a, b, fields),
                          PROMPT_VERSION, max_tokens=900)
        spend.add(answer)
        return read_rating(answer.json, fields) if answer.ok else {}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        decided = list(pool.map(decide, rated))
    results = [(row, combine(row, a, b, d)) for (row, a, b), d in zip(rated, decided)]

    # ---- files
    base = ["paper", "reader", "claim_no", "pipe_claim_id", "estimate"]
    gold_cols = ["population", "subgroup", "intervention", "comparator", "outcome", "window", "role"]
    pipe_cols = ["pipe_population", "pipe_analysis_population", "pipe_intervention", "pipe_comparator",
                 "pipe_outcome", "pipe_time_frame"]

    def flat(row, final):
        line = {"paper": row["paper"], "reader": row["reader"], "claim_no": row["claim_no"],
                "pipe_claim_id": row["pipe_claim_id"], "estimate": estimate_text(row)}
        line.update({f"gold_{c}": row.get(c, "") for c in gold_cols})
        line.update({c: row.get(c, "") for c in pipe_cols})
        for field in FIELDS:
            f = final[field]
            line.update({f"{field}": f["final"], f"{field}_note": f["note"], f"{field}_how": f["how"],
                         f"{field}_rater1": f["a"], f"{field}_rater2": f["b"]})
        return line

    lines = [flat(row, final) for row, final in results]
    with open(out_dir / "field_agreement_rows.csv", "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(lines[0].keys()) if lines else base)
        writer.writeheader()
        writer.writerows(lines)

    problem = [(row, final) for row, final in results
               if any(final[f]["final"] in ("different", "pipeline_blank", "unrated") for f in FIELDS)]
    clean = [(row, final) for row, final in results if (row, final) not in problem]
    random.Random(20261218).shuffle(clean)
    review = [("a field is different, missing or unrated", r, f) for r, f in problem] + \
             [("random sample of the others", r, f) for r, f in clean[:args.sample]]
    with open(out_dir / "field_agreement_to_review.csv", "w", encoding="utf-8-sig", newline="") as handle:
        names = (["why_listed", *base] + [f"gold_{c}" for c in gold_cols] + pipe_cols
                 + [x for field in FIELDS for x in (f"{field}_model", f"{field}_note", f"{field}_reviewer")]
                 + ["reviewer_comment"])
        writer = csv.DictWriter(handle, fieldnames=names)
        writer.writeheader()
        for why, row, final in review:
            line = flat(row, final)
            out = {"why_listed": why, **{k: line[k] for k in base},
                   **{f"gold_{c}": line[f"gold_{c}"] for c in gold_cols}, **{c: line[c] for c in pipe_cols},
                   "reviewer_comment": ""}
            for field in FIELDS:
                out.update({f"{field}_model": line[field], f"{field}_note": line[f"{field}_note"],
                            f"{field}_reviewer": ""})
            writer.writerow(out)

    summary = {"strict_folder": str(args.strict), "set": scored_set, "readers": args.readers,
               "prompt_version": PROMPT_VERSION, "raters": [RATER_A, RATER_B], "third_model": ADJUDICATOR,
               "calls_sent": chat.calls, "cost_usd_reported": round(spend.total, 4),
               "answers_without_a_reported_cost": spend.unpriced, "stopped_at_cost_cap": spend.over(),
               "pairs_in_review_file": {"problem": len(problem), "sample": min(args.sample, len(clean))},
               **summarise(results)}
    (out_dir / "field_agreement_summary.json").write_text(
        json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")

    print_table("POOLED", summary["pooled"])
    for paper, t in summary["by_paper"].items():
        print_table(paper, t)
    print(f"\ncalls sent {chat.calls}, cost reported ${spend.total:.3f}"
          + (f" ({spend.unpriced} answers had no cost reported)" if spend.unpriced else "")
          + ("; STOPPED at the cost cap: results are incomplete" if spend.over() else ""))
    print(f"files in {out_dir}: field_agreement_rows.csv, field_agreement_to_review.csv "
          f"({len(problem)} pairs with a problem field + {min(args.sample, len(clean))} sampled), "
          "field_agreement_summary.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
