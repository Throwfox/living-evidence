"""Build a small SQLite index from an Athena (OMOP vocabulary) download.

usage: python3 -I build_athena_index.py <athena_dir> <out.sqlite>

Keeps only what the normalizer needs:
- SNOMED standard concepts in the Condition, Procedure, Observation and
  Measurement domains (populations, outcomes, procedures, death);
- RxNorm / RxNorm Extension standard ingredients (single drugs);
- all ATC classes (drug classes; ancestors of RxNorm ingredients).
Adds English synonyms, the ancestor table restricted to kept concepts, and an
FTS5 full-text index over names + synonyms. Reads the CSVs as data only.
"""
import csv
import sqlite3
import sys
import time
from pathlib import Path

csv.field_size_limit(10_000_000)
SNOMED_DOMAINS = {"Condition", "Procedure", "Observation", "Measurement"}
ENGLISH = "4180186"


def rows(path):
    with open(path, encoding="utf-8", newline="") as fh:
        r = csv.reader(fh, delimiter="\t", quoting=csv.QUOTE_NONE)
        header = next(r)
        idx = {h: i for i, h in enumerate(header)}
        for row in r:
            yield idx, row


def main():
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    db = sqlite3.connect(out)
    db.executescript("""
        PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
        CREATE TABLE concept(concept_id INTEGER PRIMARY KEY, name TEXT, domain TEXT, vocab TEXT,
                             cls TEXT, code TEXT, standard TEXT);
        CREATE TABLE synonym(concept_id INTEGER, name TEXT);
        CREATE TABLE ancestor(ancestor INTEGER, descendant INTEGER, min_sep INTEGER, max_sep INTEGER);
    """)
    t0 = time.time()
    keep = set()
    batch = []
    for idx, r in rows(src / "CONCEPT.csv"):
        if r[idx["invalid_reason"]]:
            continue
        vocab, std, dom, cls = r[idx["vocabulary_id"]], r[idx["standard_concept"]], r[idx["domain_id"]], r[idx["concept_class_id"]]
        ok = ((vocab == "SNOMED" and std == "S" and dom in SNOMED_DOMAINS)
              or (vocab in ("RxNorm", "RxNorm Extension") and std == "S" and cls == "Ingredient")
              or vocab == "ATC")
        if not ok:
            continue
        cid = int(r[idx["concept_id"]])
        keep.add(cid)
        batch.append((cid, r[idx["concept_name"]], dom, vocab, cls, r[idx["concept_code"]], std))
        if len(batch) >= 50000:
            db.executemany("INSERT INTO concept VALUES (?,?,?,?,?,?,?)", batch); batch = []
    db.executemany("INSERT INTO concept VALUES (?,?,?,?,?,?,?)", batch); batch = []
    print(f"concepts kept: {len(keep):,}  ({time.time()-t0:.0f}s)", flush=True)

    n = 0
    for idx, r in rows(src / "CONCEPT_SYNONYM.csv"):
        cid = int(r[idx["concept_id"]])
        if cid in keep and r[idx["language_concept_id"]] == ENGLISH:
            batch.append((cid, r[idx["concept_synonym_name"]])); n += 1
            if len(batch) >= 50000:
                db.executemany("INSERT INTO synonym VALUES (?,?)", batch); batch = []
    db.executemany("INSERT INTO synonym VALUES (?,?)", batch); batch = []
    print(f"synonyms kept: {n:,}  ({time.time()-t0:.0f}s)", flush=True)

    n = 0
    for idx, r in rows(src / "CONCEPT_ANCESTOR.csv"):
        a, d = int(r[0]), int(r[1])
        if a in keep and d in keep:
            batch.append((a, d, int(r[2]), int(r[3]))); n += 1
            if len(batch) >= 100000:
                db.executemany("INSERT INTO ancestor VALUES (?,?,?,?)", batch); batch = []
    db.executemany("INSERT INTO ancestor VALUES (?,?,?,?)", batch); batch = []
    print(f"ancestor rows kept: {n:,}  ({time.time()-t0:.0f}s)", flush=True)

    db.executescript("""
        CREATE INDEX anc_d ON ancestor(descendant);
        CREATE INDEX anc_a ON ancestor(ancestor);
        CREATE INDEX syn_c ON synonym(concept_id);
        CREATE VIRTUAL TABLE fts USING fts5(concept_id UNINDEXED, text, tokenize='porter unicode61');
        INSERT INTO fts SELECT concept_id, name FROM concept;
        INSERT INTO fts SELECT concept_id, name FROM synonym;
        CREATE TABLE meta(key TEXT, value TEXT);
    """)
    db.execute("INSERT INTO meta VALUES ('source', ?)", (str(src.name),))
    db.commit()
    for row in db.execute("SELECT vocab, domain, cls, COUNT(*) FROM concept GROUP BY 1,2,3 ORDER BY 4 DESC LIMIT 15"):
        print("  ", row)
    print(f"done in {time.time()-t0:.0f}s -> {out} ({out.stat().st_size/1e6:.0f} MB)")


if __name__ == "__main__":
    main()
