#!/usr/bin/env python3
"""
search_database.py — Search a CSV/Excel TTE database by PICO keywords.

Usage:
    python search_database.py --db Extracted_database_0420.csv \
        --P "adults,65,older" \
        --I "influenza vaccine" \
        --C "unvaccinated" \
        --O "hospitalization" \
        --DS "claims" \
        [--output results.csv] [--min-combined 8] [--top N]
"""

import argparse
import re
import pandas as pd


PICO_COLUMNS = {
    "P": ["Population", "InclusionCriteria", "Age Inlcusion", "Region", "HealthcareContext"],
    "I": ["TreatmentGroup", "Vaccine Type", "ClinicalDomain", "DoseSchedule",
          "identify the exposure", "Objectives"],
    "C": ["ComparatorGroup", "ComparatorDetails"],
    "O": ["PrimaryOutcome", "SecondaryOutcomes", "SafetyOutcomes",
          "outcomes definations", "Objectives"],
    "DS": ["DataSourceType", "DataSourceName_norm", "DataSourceName", "DataSourceOther"],
}

TTE_COLUMNS = ["Mentioned", "StudyType", "Methods", "Methods.detail",
               "ProtocolOutlined", "ProtocolRegistration"]

COMPLETENESS_COLUMNS = {
    "design": ["StudyType", "Mentioned"],
    "eligibility": ["InclusionCriteria", "ExclusionCriteria"],
    "data_source": ["DataSourceType", "DataSourceName"],
    "exposure": ["identify the exposure", "definitions of vaccinated status"],
    "outcome": ["Codes", "outcomes definations", "PrimaryOutcome"],
}


def load_database(path: str) -> pd.DataFrame:
    if path.endswith((".xlsx", ".xls")):
        df = pd.read_excel(path)
    else:
        df = pd.read_csv(path, encoding="utf-8-sig")
    df.columns = [c.strip() for c in df.columns]
    return df


def normalize(text) -> str:
    if pd.isna(text):
        return ""
    return str(text).lower().strip()


def score_component(row: pd.Series, columns: list, keywords: list) -> float:
    """1.0 = all keywords hit, 0.75 = partial hit, 0.0 = no hit. 0.75 if no keywords given."""
    if not keywords:
        return 0.75
    combined = " ".join(normalize(row.get(c, "")) for c in columns if c in row.index)
    hits = sum(1 for kw in keywords if kw.lower() in combined)
    if hits == len(keywords):
        return 1.0
    return 0.75 if hits > 0 else 0.0


def score_completeness(row: pd.Series) -> int:
    score = 0
    for cols in COMPLETENESS_COLUMNS.values():
        vals = [normalize(row.get(c, "")) for c in cols if c in row.index]
        if any(v and v not in ("nan", "no", "n/a", "none") for v in vals):
            score += 1
    return score


def tte_bonus(row: pd.Series) -> int:
    if "explicit" in normalize(row.get("Mentioned", "")):
        return 1
    for col in TTE_COLUMNS:
        val = normalize(row.get(col, ""))
        if "target trial emulation" in val or "emulated trial" in val:
            return 1
    return 0


def parse_keywords(s: str) -> list:
    if not s:
        return []
    return [k.strip() for k in re.split(r"[,;]", s) if k.strip()]


def search_and_score(df: pd.DataFrame, pico: dict) -> pd.DataFrame:
    results = []
    for _, row in df.iterrows():
        scores = {comp: score_component(row, PICO_COLUMNS[comp], kws)
                  for comp, kws in pico.items()}

        # Hard filter: critical components
        if any(scores.get(k, 0.75) == 0.0 for k in ["I", "C", "O"]):
            continue
        if sum(1 for v in scores.values() if v == 0.0) >= 2:
            continue

        relevance = sum(scores.values())
        completeness = score_completeness(row)
        bonus = tte_bonus(row)
        combined = relevance * 2 + completeness + bonus

        results.append({
            "Id": row.get("Id", ""),
            "Title": row.get("Title", ""),
            "Authors": row.get("Authors", ""),
            "Year": row.get("Year", ""),
            "Journal": row.get("Journal", ""),
            "doi": row.get("doi", ""),
            "Region": row.get("Region", ""),
            "DataSourceType": row.get("DataSourceType", ""),
            "DataSourceName_norm": row.get("DataSourceName_norm", ""),
            "StudyType": row.get("StudyType", ""),
            "Mentioned": row.get("Mentioned", ""),
            "P_score": scores.get("P", 0.75),
            "I_score": scores.get("I", 0.75),
            "C_score": scores.get("C", 0.75),
            "O_score": scores.get("O", 0.75),
            "DS_score": scores.get("DS", 0.75),
            "relevance_score": round(relevance, 2),
            "completeness_score": completeness,
            "tte_bonus": bonus,
            "combined_score": round(combined, 2),
            "Population": row.get("Population", ""),
            "TreatmentGroup": row.get("TreatmentGroup", ""),
            "ComparatorGroup": row.get("ComparatorGroup", ""),
            "PrimaryOutcome": row.get("PrimaryOutcome", ""),
            "InclusionCriteria": row.get("InclusionCriteria", ""),
            "ExclusionCriteria": row.get("ExclusionCriteria", ""),
            "ExposureAscertainment": row.get("identify the exposure", ""),
            "OutcomeCodes": row.get("Codes", ""),
        })

    if not results:
        return pd.DataFrame()
    out = pd.DataFrame(results)
    return out.sort_values(["combined_score", "relevance_score"], ascending=False)


def print_table(df: pd.DataFrame) -> None:
    if df.empty:
        print("No papers passed the hard filter.")
        return
    print(f"\n{'Rank':<5} {'Combined':>8} {'Rel':>5} {'Comp':>5} {'TTE':>4}  Title")
    print("-" * 100)
    for rank, (_, row) in enumerate(df.iterrows(), 1):
        title = str(row.get("Title", ""))[:70]
        print(f"{rank:<5} {row['combined_score']:>8.1f} {row['relevance_score']:>5.2f} "
              f"{row['completeness_score']:>5} {row['tte_bonus']:>4}  {title}")
    print(f"\nTotal: {len(df)} papers")


def main():
    parser = argparse.ArgumentParser(description="Search TTE database by PICO keywords")
    parser.add_argument("--db", required=True, help="CSV or Excel file path")
    parser.add_argument("--P", default="", help="Population keywords (comma-separated)")
    parser.add_argument("--I", default="", help="Intervention keywords")
    parser.add_argument("--C", default="", help="Comparator keywords")
    parser.add_argument("--O", default="", help="Outcome keywords")
    parser.add_argument("--DS", default="", help="Data source keywords")
    parser.add_argument("--output", default="", help="Output CSV path")
    parser.add_argument("--min-combined", type=float, default=8.0)
    parser.add_argument("--top", type=int, default=0)
    args = parser.parse_args()

    df = load_database(args.db)
    print(f"Loaded {len(df)} papers from {args.db}")

    pico = {k: parse_keywords(getattr(args, k)) for k in ["P", "I", "C", "O", "DS"]}
    results = search_and_score(df, pico)

    if not results.empty:
        results = results[results["combined_score"] >= args.min_combined]
    if args.top > 0 and not results.empty:
        results = results.head(args.top)

    print_table(results)

    if args.output:
        if not results.empty:
            results.to_csv(args.output, index=False)
            print(f"\nSaved to {args.output}")
        else:
            print("\nNo results to save.")


if __name__ == "__main__":
    main()
