"""Candidate retrieval from the local Athena index (exact name/synonym first, then FTS5 BM25)."""
import re
import sqlite3

STOP = {"of", "the", "and", "or", "with", "in", "to", "for", "a", "an", "by", "on", "use", "users", "user"}

SCOPE = {
    # facet -> SQL condition on concept (alias c)
    # W1 (2026-11-22): no SNOMED morphologic abnormalities for population/outcome. They are tissue
    # types, not diseases, sit outside the condition hierarchy, and caused most reviewer disagreements
    # in the W0 pilot (e.g. "Hepatocellular carcinoma (morphologic abnormality)" vs the disorder).
    "population": "c.vocab='SNOMED' AND c.domain IN ('Condition','Observation') AND c.cls != 'Morph Abnormality'",
    "outcome": "c.vocab='SNOMED' AND c.domain IN ('Condition','Observation','Procedure','Measurement') "
               "AND c.cls != 'Morph Abnormality'",
    "drug": "(c.vocab IN ('RxNorm','RxNorm Extension') OR c.vocab='ATC')",
    "procedure": "c.vocab='SNOMED' AND c.domain='Procedure'",
}


def scope_for(facet, concept_type):
    if facet in ("intervention", "comparator"):
        return SCOPE["procedure"] if concept_type == "procedure" else SCOPE["drug"]
    return SCOPE[facet]


def _tokens(term):
    return [t for t in re.findall(r"[a-z0-9]+", term.lower()) if t not in STOP]


# Local alias layer: common drug-class wordings -> WHO ATC class codes.
_ATC_ALIASES = {
    ("glucagon-like peptide-1 receptor agonist", "glp-1 receptor agonist", "glp-1 ra", "glp-1 analogue",
     "glucagon-like peptide-1 analogue", "incretin mimetic", "glp-1 receptor agonists"): ["A10BJ"],
    ("dipeptidyl peptidase 4 inhibitor", "dipeptidyl peptidase-4 inhibitor", "dpp-4 inhibitor", "dpp4 inhibitor"): ["A10BH"],
    ("sodium-glucose cotransporter 2 inhibitor", "sodium-glucose co-transporter 2 inhibitor", "sglt2 inhibitor",
     "sglt-2 inhibitor"): ["A10BK"],
    ("sulfonylurea",): ["A10BB"], ("thiazolidinedione",): ["A10BG"], ("biguanide",): ["A10BA"],
    ("alpha-glucosidase inhibitor", "alpha glucosidase inhibitor"): ["A10BF"],
    ("insulin", "insulin analogue", "basal insulin", "insulin therapy"): ["A10A"],
    ("antidiabetic agent", "antidiabetic medication", "antidiabetic drug", "glucose-lowering drug",
     "glucose-lowering medication", "glucose lowering drug", "hypoglycemic agent", "oral antidiabetic drug",
     "antidiabetic agents", "anti-diabetes medication"): ["A10", "A10B"],
    ("anti-obesity medication", "antiobesity drug", "anti-obesity agent", "anti-obesity drug"): ["A08A"],
}
ALIASES = {name: codes for names, codes in _ATC_ALIASES.items() for name in names}


def alias_codes(term):
    t = term.lower().strip()
    return ALIASES.get(t) or ALIASES.get(t[:-1] if t.endswith("s") else t) or []


class Retriever:
    def __init__(self, db_path):
        self.db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, check_same_thread=False)

    def _describe(self, cid):
        c = self.db.execute("SELECT concept_id,name,domain,vocab,cls,code FROM concept WHERE concept_id=?", (cid,)).fetchone()
        parents = [r[0] for r in self.db.execute(
            "SELECT p.name FROM ancestor a JOIN concept p ON p.concept_id=a.ancestor "
            "WHERE a.descendant=? AND a.min_sep=1 ORDER BY p.vocab='ATC' DESC LIMIT 2", (cid,))]
        return {"concept_id": c[0], "name": c[1], "domain": c[2], "vocab": c[3], "class": c[4],
                "code": c[5], "parents": parents}

    _memo = {}

    def candidates(self, term, facet, concept_type, k=10):
        key = (term.lower().strip(), scope_for(facet, concept_type), facet in ("intervention", "comparator"), k)
        if key not in self._memo:
            self._memo[key] = self._candidates(term, facet, concept_type, k)
        return self._memo[key]

    def _candidates(self, term, facet, concept_type, k=10):
        where = scope_for(facet, concept_type)
        found = []
        # 0. local alias layer (drug classes -> ATC), only for drug facets
        if facet in ("intervention", "comparator"):
            for code in alias_codes(term):
                row = self.db.execute("SELECT concept_id FROM concept WHERE vocab='ATC' AND code=?", (code,)).fetchone()
                if row and row[0] not in found:
                    found.append(row[0])
        # 1. exact name or synonym (case-insensitive)
        q = f"""SELECT c.concept_id FROM concept c WHERE {where} AND lower(c.name)=lower(?)
                UNION SELECT c.concept_id FROM synonym s JOIN concept c ON c.concept_id=s.concept_id
                WHERE {where} AND lower(s.name)=lower(?)"""
        for (cid,) in self.db.execute(q, (term, term)):
            if cid not in found:
                found.append(cid)
        # 2. FTS5: all tokens, then any token
        toks = _tokens(term)
        if toks:
            for op in (" AND ", " OR "):
                if len(found) >= k:
                    break
                match = op.join(f'"{t}"' for t in toks)
                q = f"""SELECT x.concept_id, min(x.s) AS s FROM
                          (SELECT concept_id, bm25(fts) AS s FROM fts WHERE fts MATCH ? ORDER BY s LIMIT 3000) x
                        JOIN concept c ON c.concept_id=x.concept_id
                        WHERE {where} GROUP BY x.concept_id ORDER BY s, length(c.name) LIMIT ?"""
                for cid, _ in self.db.execute(q, (match, k * 3)):
                    if cid not in found:
                        found.append(int(cid))
                    if len(found) >= k:
                        break
        return [self._describe(c) for c in found[:k]]

    def ancestors(self, cid):
        return {r[0]: r[1] for r in self.db.execute(
            "SELECT ancestor, min_sep FROM ancestor WHERE descendant=?", (cid,))}
