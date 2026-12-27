"""The Athena (OMOP) vocabulary as a small SQLite index.

An Athena download is several gigabytes of CSV. The coding and synthesis steps
need only a part of it: standard SNOMED CT concepts for conditions, procedures,
observations and measurements; RxNorm ingredients; ATC classes; their English
synonyms; and the ancestor links between them. `build_index` extracts that part
into one SQLite file with a full-text index, and `AthenaIndex` reads it.

Neither the download nor the index belongs in git. Their locations come from
`config.json` ("standard_vocab"), relative to the config file.

Ported from experiments/normalizer-pilot (build_athena_index.py, retrieve.py).
"""
from __future__ import annotations

import csv
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from living_evidence.tools.synthesis.vocabulary import Concept

REQUIRED_FILES = ("CONCEPT.csv", "CONCEPT_SYNONYM.csv", "CONCEPT_ANCESTOR.csv")
VOCABULARIES = ("SNOMED", "RxNorm", "RxNorm Extension", "ATC")
_SNOMED_DOMAINS = {"Condition", "Procedure", "Observation", "Measurement"}
_ENGLISH = "4180186"
_STOP = {"of", "the", "and", "or", "with", "in", "to", "for", "a", "an", "by", "on", "use",
         "users", "user"}

# Common wordings for drug classes, mapped to WHO ATC class codes. A full-text
# search does not find "GLP-1 receptor agonist" under ATC's "GLP-1 analogues".
_ATC_ALIASES = {
    ("glucagon-like peptide-1 receptor agonist", "glp-1 receptor agonist", "glp-1 ra",
     "glp-1 analogue", "glucagon-like peptide-1 analogue", "incretin mimetic"): ["A10BJ"],
    ("dipeptidyl peptidase 4 inhibitor", "dipeptidyl peptidase-4 inhibitor", "dpp-4 inhibitor",
     "dpp4 inhibitor"): ["A10BH"],
    ("sodium-glucose cotransporter 2 inhibitor", "sodium-glucose co-transporter 2 inhibitor",
     "sglt2 inhibitor", "sglt-2 inhibitor"): ["A10BK"],
    ("sulfonylurea",): ["A10BB"], ("thiazolidinedione",): ["A10BG"], ("biguanide",): ["A10BA"],
    ("alpha-glucosidase inhibitor", "alpha glucosidase inhibitor"): ["A10BF"],
    ("insulin", "insulin analogue", "basal insulin", "insulin therapy"): ["A10A"],
    ("antidiabetic agent", "antidiabetic medication", "antidiabetic drug", "glucose-lowering drug",
     "glucose-lowering medication", "glucose lowering drug", "hypoglycemic agent",
     "oral antidiabetic drug", "anti-diabetes medication"): ["A10", "A10B"],
    ("anti-obesity medication", "antiobesity drug", "anti-obesity agent",
     "anti-obesity drug"): ["A08A"],
}
_ALIASES = {name: codes for names, codes in _ATC_ALIASES.items() for name in names}

# What may be offered as a candidate for each kind of label. Tissue types
# ("morphologic abnormality") are not diseases and sit outside the condition
# hierarchy, so they are never offered for a population or an outcome.
_SCOPE = {
    "population": ("c.vocab='SNOMED' AND c.domain IN ('Condition','Observation') "
                   "AND c.cls != 'Morph Abnormality'"),
    "outcome": ("c.vocab='SNOMED' AND c.domain IN ('Condition','Observation','Procedure',"
                "'Measurement') AND c.cls != 'Morph Abnormality'"),
    "drug": "(c.vocab IN ('RxNorm','RxNorm Extension') OR c.vocab='ATC')",
    "procedure": "c.vocab='SNOMED' AND c.domain='Procedure'",
}


class VocabularyMissing(RuntimeError):
    """The Athena files or the index built from them are not where config says."""


def vocabulary_paths(cfg: dict[str, Any], config_path: str | Path) -> tuple[Path, Path]:
    """(Athena folder, index file) from config, relative to the config file.
    Defaults: `athena/` and `.cache/athena-index.sqlite` beside config.json."""
    base = Path(config_path).expanduser().resolve().parent
    settings = cfg.get("standard_vocab") or {}

    def place(key: str, default: str) -> Path:
        path = Path(str(settings.get(key) or default)).expanduser()
        return path if path.is_absolute() else base / path

    return place("athena_dir", "athena"), place("index_path", ".cache/athena-index.sqlite")


def _rows(path: Path):
    csv.field_size_limit(10_000_000)
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle, delimiter="\t", quoting=csv.QUOTE_NONE)
        header = {name: i for i, name in enumerate(next(reader))}
        for row in reader:
            yield header, row


def release_info(athena_dir: str | Path) -> dict[str, Any]:
    """Which Athena release a download is. The version string is in
    VOCABULARY.csv when the download includes it; otherwise the latest concept
    start date of each vocabulary bounds it (a release cannot be older)."""
    folder = Path(athena_dir)
    version = None
    vocabulary_file = folder / "VOCABULARY.csv"
    if vocabulary_file.is_file():
        for header, row in _rows(vocabulary_file):
            if row[header["vocabulary_id"]] == "None":
                version = row[header["vocabulary_version"]] or None
                break
    concept_file = folder / "CONCEPT.csv"
    modified = (datetime.fromtimestamp(concept_file.stat().st_mtime, timezone.utc)
                .strftime("%Y-%m-%d") if concept_file.is_file() else None)
    return {"version": version, "files_modified": modified, "folder": folder.name}


def build_index(athena_dir: str | Path, out_path: str | Path, *, on_progress=None) -> dict[str, Any]:
    """Build the index from an Athena download. Returns its release information."""
    folder, out = Path(athena_dir), Path(out_path)
    missing = [name for name in REQUIRED_FILES if not (folder / name).is_file()]
    if missing:
        raise VocabularyMissing(
            f"{folder} does not contain {', '.join(missing)}. Download the vocabularies "
            "SNOMED, RxNorm, RxNorm Extension and ATC from https://athena.ohdsi.org and "
            "unzip them there (see the README).")
    say = on_progress or (lambda _message: None)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".building")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript("""
        PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
        CREATE TABLE concept(concept_id INTEGER PRIMARY KEY, name TEXT, domain TEXT, vocab TEXT,
                             cls TEXT, code TEXT, standard TEXT);
        CREATE TABLE synonym(concept_id INTEGER, name TEXT);
        CREATE TABLE ancestor(ancestor INTEGER, descendant INTEGER, min_sep INTEGER);
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
    """)
    keep: set[int] = set()
    latest: dict[str, str] = {}
    batch: list[tuple] = []

    def flush(statement: str) -> None:
        if batch:
            db.executemany(statement, batch)
            batch.clear()

    for header, row in _rows(folder / "CONCEPT.csv"):
        vocab = row[header["vocabulary_id"]]
        if vocab not in VOCABULARIES or row[header["invalid_reason"]]:
            continue
        start = row[header["valid_start_date"]].replace("-", "")
        if start < "2099" and start > latest.get(vocab, ""):
            latest[vocab] = start
        standard, domain = row[header["standard_concept"]], row[header["domain_id"]]
        concept_class = row[header["concept_class_id"]]
        wanted = (vocab == "ATC"
                  or (vocab == "SNOMED" and standard == "S" and domain in _SNOMED_DOMAINS)
                  or (vocab in ("RxNorm", "RxNorm Extension") and standard == "S"
                      and concept_class == "Ingredient"))
        if not wanted:
            continue
        concept_id = int(row[header["concept_id"]])
        keep.add(concept_id)
        batch.append((concept_id, row[header["concept_name"]], domain, vocab, concept_class,
                      row[header["concept_code"]], standard))
        if len(batch) >= 50_000:
            flush("INSERT INTO concept VALUES (?,?,?,?,?,?,?)")
    flush("INSERT INTO concept VALUES (?,?,?,?,?,?,?)")
    say(f"concepts kept: {len(keep):,}")

    for header, row in _rows(folder / "CONCEPT_SYNONYM.csv"):
        concept_id = int(row[header["concept_id"]])
        if concept_id in keep and row[header["language_concept_id"]] == _ENGLISH:
            batch.append((concept_id, row[header["concept_synonym_name"]]))
            if len(batch) >= 50_000:
                flush("INSERT INTO synonym VALUES (?,?)")
    flush("INSERT INTO synonym VALUES (?,?)")
    say("synonyms loaded")

    links = 0
    for header, row in _rows(folder / "CONCEPT_ANCESTOR.csv"):
        ancestor = int(row[header["ancestor_concept_id"]])
        descendant = int(row[header["descendant_concept_id"]])
        if ancestor in keep and descendant in keep:
            batch.append((ancestor, descendant, int(row[header["min_levels_of_separation"]])))
            links += 1
            if len(batch) >= 100_000:
                flush("INSERT INTO ancestor VALUES (?,?,?)")
    flush("INSERT INTO ancestor VALUES (?,?,?)")
    say(f"ancestor links kept: {links:,}")

    db.executescript("""
        CREATE INDEX ancestor_by_descendant ON ancestor(descendant);
        CREATE INDEX synonym_by_concept ON synonym(concept_id);
        CREATE INDEX concept_by_code ON concept(vocab, code);
        CREATE VIRTUAL TABLE fts USING fts5(concept_id UNINDEXED, text, tokenize='porter unicode61');
        INSERT INTO fts SELECT concept_id, name FROM concept;
        INSERT INTO fts SELECT concept_id, name FROM synonym;
    """)
    info = {**release_info(folder), "latest_valid_start": latest, "concepts": len(keep),
            "ancestor_links": links,
            "built": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    import json
    db.execute("INSERT INTO meta VALUES ('info', ?)", (json.dumps(info),))
    db.commit()
    db.close()
    tmp.replace(out)
    return info


class AthenaIndex:
    """Reads the index. Implements the synthesis `Vocabulary` interface and the
    candidate retrieval the coding step uses."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True,
                                   check_same_thread=False)
        self._ancestors: dict[int, dict[int, int]] = {}
        self._candidates: dict[tuple, list[dict[str, Any]]] = {}
        # One connection shared by the coding step's worker threads.
        self._lock = threading.RLock()
        self._names_ready = False

    def meta(self) -> dict[str, Any]:
        import json
        with self._lock:
            row = self._db.execute("SELECT value FROM meta WHERE key='info'").fetchone()
        return json.loads(row[0]) if row else {}

    def release(self) -> str:
        """One line naming the vocabulary release, for the records a run writes."""
        info = self.meta()
        if info.get("version"):
            return str(info["version"])
        dates = info.get("latest_valid_start") or {}
        latest = max(dates.values()) if dates else "unknown"
        return f"Athena download (no version file; content up to {latest})"

    @staticmethod
    def _concept(row) -> Concept | None:
        if row is None:
            return None
        return Concept(concept_id=row[0], name=row[1], domain=row[2], vocabulary=row[3],
                       concept_class=row[4], code=row[5])

    def concept(self, concept_id: int) -> Concept | None:
        with self._lock:
            return self._concept(self._db.execute(
                "SELECT concept_id,name,domain,vocab,cls,code FROM concept WHERE concept_id=?",
                (concept_id,)).fetchone())

    def by_code(self, vocabulary: str, code: str) -> Concept | None:
        with self._lock:
            return self._concept(self._db.execute(
                "SELECT concept_id,name,domain,vocab,cls,code FROM concept WHERE vocab=? AND code=?",
                (vocabulary, code)).fetchone())

    def ancestors(self, concept_id: int) -> dict[int, int]:
        with self._lock:
            if concept_id not in self._ancestors:
                found = {concept_id: 0}
                for ancestor, separation in self._db.execute(
                        "SELECT ancestor, min_sep FROM ancestor WHERE descendant=?",
                        (concept_id,)).fetchall():
                    found[ancestor] = min(separation, found.get(ancestor, separation))
                self._ancestors[concept_id] = found
            return self._ancestors[concept_id]

    def _by_name(self) -> None:
        """Every name and synonym in lower case, indexed in memory for this connection: the
        first exact search takes half a second, and the others none instead of a scan each."""
        if not self._names_ready:
            self._db.execute("PRAGMA temp_store=MEMORY")
            self._db.execute("CREATE TEMP TABLE named AS SELECT lower(name) AS name, concept_id FROM concept "
                             "UNION ALL SELECT lower(name), concept_id FROM synonym")
            self._db.execute("CREATE INDEX temp.named_by_name ON named(name)")
            self._names_ready = True

    # --- candidate retrieval for the coding step ---------------------------------------

    def _describe(self, concept_id: int) -> dict[str, Any]:
        concept = self.concept(concept_id)
        parents = [row[0] for row in self._db.execute(
            "SELECT p.name FROM ancestor a JOIN concept p ON p.concept_id=a.ancestor "
            "WHERE a.descendant=? AND a.min_sep=1 ORDER BY p.vocab='ATC' DESC LIMIT 2",
            (concept_id,))]
        return {"concept_id": concept.concept_id, "name": concept.name, "domain": concept.domain,
                "vocab": concept.vocabulary, "class": concept.concept_class,
                "code": concept.code, "parents": parents}

    def candidates(self, term: str, facet: str, concept_type: str, k: int = 10) -> list[dict[str, Any]]:
        """Concepts a label could mean: class aliases first (for drugs), then an
        exact name or synonym, then a full-text match on all words, then on any."""
        with self._lock:
            return self._candidates_locked(term, facet, concept_type, k)

    def _candidates_locked(self, term: str, facet: str, concept_type: str,
                           k: int) -> list[dict[str, Any]]:
        drug_facet = facet in ("intervention", "comparator")
        where = _SCOPE["procedure" if drug_facet and concept_type == "procedure"
                       else "drug" if drug_facet else facet]
        key = (term.lower().strip(), where, drug_facet, k)
        if key in self._candidates:
            return self._candidates[key]
        found: list[int] = []
        if drug_facet:
            text = term.lower().strip()
            for code in _ALIASES.get(text) or _ALIASES.get(text[:-1] if text.endswith("s") else text) or []:
                row = self._db.execute(
                    "SELECT concept_id FROM concept WHERE vocab='ATC' AND code=?", (code,)).fetchone()
                if row and row[0] not in found:
                    found.append(row[0])
        self._by_name()
        exact = (f"SELECT DISTINCT c.concept_id FROM named n JOIN concept c ON c.concept_id=n.concept_id "
                 f"WHERE n.name=lower(?) AND {where} ORDER BY c.concept_id")
        for (concept_id,) in self._db.execute(exact, (term,)):
            if concept_id not in found:
                found.append(concept_id)
        tokens = [t for t in re.findall(r"[a-z0-9]+", term.lower()) if t not in _STOP]
        for operator in (" AND ", " OR "):
            if not tokens or len(found) >= k:
                break
            match = operator.join(f'"{t}"' for t in tokens)
            ranked = (f"SELECT x.concept_id, min(x.s) AS s FROM (SELECT concept_id, bm25(fts) AS s "
                      f"FROM fts WHERE fts MATCH ? ORDER BY s LIMIT 3000) x "
                      f"JOIN concept c ON c.concept_id=x.concept_id WHERE {where} "
                      f"GROUP BY x.concept_id ORDER BY s, length(c.name) LIMIT ?")
            for concept_id, _score in self._db.execute(ranked, (match, k * 3)):
                if concept_id not in found:
                    found.append(int(concept_id))
                if len(found) >= k:
                    break
        self._candidates[key] = [self._describe(c) for c in found[:k]]
        return self._candidates[key]


def open_index(cfg: dict[str, Any], config_path: str | Path) -> AthenaIndex:
    """Open the index config points to, or say how to build it."""
    athena_dir, index_path = vocabulary_paths(cfg, config_path)
    if not index_path.is_file():
        raise VocabularyMissing(
            f"the vocabulary index {index_path} has not been built. Put the Athena download in "
            f"{athena_dir} and run: living-evidence vocab-index build --config {config_path}")
    return AthenaIndex(index_path)
