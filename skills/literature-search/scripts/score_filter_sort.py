"""
TTE Paper Search — Score calculation, hard filtering, and sorted output.

Input CSV columns (required):
    pmid, title, P, I, C, O, DS, completeness, tte_bonus

    P / I / C / O / DS  : component scores — one of {0, 0.75, 1}
    completeness        : integer 0–5
    tte_bonus           : 0 or 1

Optional columns (passed through to output):
    year, authors, journal, doi, note

Scoring:
    relevance_score  = P + I + C + O + DS                       [0–5]
    combined_score   = (relevance_score × 2) + completeness + tte_bonus  [0–16]

Hard filters (applied before scoring):
    • Any of {I, C, O} == 0  → exclude immediately
    • 2 or more of {P, I, C, O, DS} == 0 → exclude

Selection threshold:
    combined_score >= 8   (or relevance_score >= 4.5 for clinical trials)

Usage:
    python score_filter_sort.py --input scored_papers.csv --output selected.csv
    python score_filter_sort.py --input scored_papers.csv --output selected.csv --min-combined 10
    python score_filter_sort.py --input scored_papers.csv --output selected.csv --json
    python score_filter_sort.py --input scored_papers.csv          # prints table, no file write
"""
import argparse
import csv
import json
import sys
from dataclasses import dataclass, field, asdict
from typing import Optional


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

COMPONENT_COLS = ("P", "I", "C", "O", "DS")
CRITICAL_COLS = ("I", "C", "O")   # zero in any → immediate exclusion
PASSTHROUGH_COLS = ("year", "authors", "journal", "doi", "note")
COLUMN_ALIASES = {
    "P": "P_score",
    "I": "I_score",
    "C": "C_score",
    "O": "O_score",
    "DS": "DS_score",
    "completeness": "completeness_score",
    "pmid": "Id",
    "title": "Title",
}


@dataclass
class Paper:
    pmid: str
    title: str
    P: float
    I: float
    C: float
    O: float
    DS: float
    completeness: int
    tte_bonus: int
    # computed
    relevance_score: float = field(init=False)
    combined_score: float = field(init=False)
    # optional passthrough
    year: str = ""
    authors: str = ""
    journal: str = ""
    doi: str = ""
    note: str = ""

    def __post_init__(self):
        self.relevance_score = round(self.P + self.I + self.C + self.O + self.DS, 4)
        self.combined_score = round(self.relevance_score * 2 + self.completeness + self.tte_bonus, 4)

    @property
    def hard_filter_reason(self) -> Optional[str]:
        """Return exclusion reason string, or None if paper passes."""
        for col in CRITICAL_COLS:
            if getattr(self, col) == 0:
                return f"{col}=0 (critical component zero)"
        zeros = [col for col in COMPONENT_COLS if getattr(self, col) == 0]
        if len(zeros) >= 2:
            return f"2+ zeros ({', '.join(zeros)})"
        return None


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def _parse_float(val: str) -> float:
    try:
        return float(val)
    except (ValueError, TypeError):
        raise ValueError(f"Cannot parse component score: {val!r}. Expected 0, 0.75, or 1.")


def _validate_component(name: str, val: float) -> None:
    if val not in (0.0, 0.75, 1.0):
        raise ValueError(f"Component {name}={val} is not a valid score (must be 0, 0.75, or 1).")


def load_papers(path: str) -> list[Paper]:
    papers: list[Paper] = []
    with open(path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        # Accept P_score/I_score/... column names from search_database.py output
        fieldnames = [k.strip() for k in (reader.fieldnames or [])]
        # Map short name → alias in the CSV (for component scores and other renamed cols)
        score_aliases = {short: alias for short, alias in COLUMN_ALIASES.items()
                         if short not in fieldnames and alias in fieldnames}
        required = {"pmid", "title"} | set(COMPONENT_COLS) | {"completeness", "tte_bonus"}
        effective_fieldnames = set(fieldnames) | set(score_aliases.keys())
        missing = required - effective_fieldnames
        if missing:
            raise ValueError(f"Input CSV missing required columns: {missing}")

        for i, row in enumerate(reader, start=2):
            row = {k.strip(): v.strip() for k, v in row.items()}
            # Remap P_score → P, I_score → I, etc. when short names are absent
            for short, alias in score_aliases.items():
                row[short] = row[alias]
            try:
                components = {col: _parse_float(row[col]) for col in COMPONENT_COLS}
                for col, val in components.items():
                    _validate_component(col, val)
                completeness = int(row["completeness"])
                tte_bonus = int(row["tte_bonus"])
                if completeness not in range(6):
                    raise ValueError(f"completeness={completeness} out of range 0–5")
                if tte_bonus not in (0, 1):
                    raise ValueError(f"tte_bonus={tte_bonus} must be 0 or 1")
                paper = Paper(
                    pmid=row["pmid"],
                    title=row["title"],
                    completeness=completeness,
                    tte_bonus=tte_bonus,
                    **components,
                    **{col: row.get(col, "") for col in PASSTHROUGH_COLS},
                )
                papers.append(paper)
            except Exception as e:
                print(f"  [row {i}] Skipped — {e}", file=sys.stderr)
    return papers


# ---------------------------------------------------------------------------
# Filter + sort
# ---------------------------------------------------------------------------

def apply_hard_filter(papers: list[Paper]) -> tuple[list[Paper], list[tuple[Paper, str]]]:
    """Return (passed, [(excluded_paper, reason)])."""
    passed, excluded = [], []
    for paper in papers:
        reason = paper.hard_filter_reason
        if reason:
            excluded.append((paper, reason))
        else:
            passed.append(paper)
    return passed, excluded


def apply_threshold(papers: list[Paper], min_combined: float = 8.0) -> tuple[list[Paper], list[Paper]]:
    """Return (selected, below_threshold)."""
    selected = [p for p in papers if p.combined_score >= min_combined]
    below = [p for p in papers if p.combined_score < min_combined]
    return selected, below


def sort_papers(papers: list[Paper]) -> list[Paper]:
    """Sort by combined_score desc, then relevance_score desc."""
    return sorted(papers, key=lambda p: (p.combined_score, p.relevance_score), reverse=True)


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

OUTPUT_COLS = [
    "rank", "pmid", "title", "year", "authors", "journal", "doi",
    "P", "I", "C", "O", "DS",
    "relevance_score", "completeness", "tte_bonus", "combined_score",
    "note",
]


def write_csv(papers: list[Paper], path: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=OUTPUT_COLS, extrasaction="ignore")
        w.writeheader()
        for rank, paper in enumerate(papers, start=1):
            row = asdict(paper)
            row["rank"] = rank
            w.writerow(row)
    print(f"Wrote {len(papers)} papers to {path}")


def write_json(papers: list[Paper], path: str) -> None:
    records = [{"rank": i + 1, **asdict(p)} for i, p in enumerate(papers)]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=2, ensure_ascii=False)
    print(f"Wrote {len(papers)} papers to {path}")


def print_table(papers: list[Paper], excluded_hard: list[tuple[Paper, str]], below_thresh: list[Paper]) -> None:
    """Print a readable summary table to stdout."""
    print(f"\n{'─'*80}")
    print(f"  SELECTED ({len(papers)} papers)  — sorted by combined score")
    print(f"{'─'*80}")
    header = f"{'Rank':<5} {'PMID':<12} {'Relevance':>10} {'Complete':>9} {'TTE':>4} {'Combined':>9}"
    print(header)
    print("─" * 55)
    for rank, p in enumerate(papers, start=1):
        print(f"{rank:<5} {p.pmid:<12} {p.relevance_score:>10.2f} {p.completeness:>9} {p.tte_bonus:>4} {p.combined_score:>9.2f}  {p.title[:45]}")

    if below_thresh:
        print(f"\n  BELOW THRESHOLD ({len(below_thresh)} papers)")
        print("─" * 55)
        for p in sort_papers(below_thresh):
            print(f"  PMID {p.pmid}  combined={p.combined_score:.2f}  {p.title[:60]}")

    if excluded_hard:
        print(f"\n  HARD-FILTERED OUT ({len(excluded_hard)} papers)")
        print("─" * 55)
        for p, reason in excluded_hard:
            print(f"  PMID {p.pmid}  [{reason}]  {p.title[:55]}")

    print(f"{'─'*80}\n")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="Score, filter, and sort TTE paper search results")
    ap.add_argument("--input", required=True, metavar="CSV", help="Scored papers CSV")
    ap.add_argument("--output", metavar="FILE", default=None, help="Output file (.csv or .json)")
    ap.add_argument("--json", action="store_true", help="Write JSON output (also inferred from --output *.json)")
    ap.add_argument("--min-combined", type=float, default=8.0, help="Minimum combined score to include (default: 8.0)")
    ap.add_argument("--quiet", action="store_true", help="Suppress table output")
    args = ap.parse_args()

    papers = load_papers(args.input)
    print(f"Loaded {len(papers)} papers from {args.input}")

    passed, excluded_hard = apply_hard_filter(papers)
    print(f"  Hard filter: {len(excluded_hard)} excluded, {len(passed)} remain")

    selected, below_thresh = apply_threshold(passed, args.min_combined)
    selected = sort_papers(selected)
    below_thresh = sort_papers(below_thresh)
    print(f"  Threshold (>={args.min_combined}): {len(selected)} selected, {len(below_thresh)} below threshold")

    if not args.quiet:
        print_table(selected, excluded_hard, below_thresh)

    if args.output:
        use_json = args.json or args.output.endswith(".json")
        if use_json:
            write_json(selected, args.output)
        else:
            write_csv(selected, args.output)


if __name__ == "__main__":
    main()
