"""Strict one-to-one scoring of the pipeline's claims against the human gold standard.

usage:
  python3 -I gold_match_strict.py --store <store> --set dev --out <out_dir>
          [--sets gold_sets.json] [--fulltext-store <store>] [--src <repo>/src]
          [--claims curated|verified|all] [--unblind-test]

Unit of scoring: one effect estimate = (measure, point estimate, CI). A gold cell
that holds two estimates ("calibrated HR ...; uncalibrated HR ...") counts as two.

How a gold estimate and a pipeline claim of the same paper relate:

  strict        same measure family, point estimate and both CI bounds equal as printed
  numbers_only  the three numbers are equal but the measure differs or one side has none
  rounded       same measure, numbers equal only after rounding (0.897 vs 0.90)
  no_ci         same measure, same point estimate, the pipeline claim has no CI
  conflict      same measure and outcome wording, point estimate or CI differs
  missed        nothing comparable

Only `strict` pairs are true positives. Pairing is one to one: each pipeline claim
is used once, so an estimate extracted twice gives one true positive and one false
positive. Where several pairings are possible, the one with the most pairs wins,
then the one whose labels agree best.

Every gold estimate also gets tags, so recall can be read under each denominator
rule without rerunning: numbers present in the text the extractor received,
sensitivity analysis, subgroup analysis, cancer outcome, source named by the reader.

No model calls. Label agreement on the strict pairs is a separate step.
"""
import argparse
import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
from pathlib import Path

HERE =Path(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, str(HERE))
from ci_check import find_pair, has_num, norm, xml_to_text  # noqa: E402

# Gold sheet paths in gold_sets.json start at the "Living Evidence" folder. In the repo
# copy, point LE_GOLD_ROOT at that folder (it holds Week1/Week2 annotation files).
ROOT = Path(os.environ.get("LE_GOLD_ROOT", str(HERE.parent)))
NUM = r"-?\s?(?:\d+(?:\.\d+)?|\.\d+)"
SEP = r"\s*%?\s*(?:-|to|,|;|and)\s*"
ABBR = r"(?<![A-Za-z])(?:a|adj|s|sd|c|w)?(?:IRR|ARD|SIR|SMR|HR|OR|RR|RD)s?(?![A-Za-z])"
FULL = (r"(?i:incidence rate ratio|absolute risk difference|hazard ratio|odds ratio|risk ratio|"
        r"relative risk|rate ratio|risk difference)")
MEASURE = re.compile(f"{ABBR}|{FULL}")
FAMILY = {"hr": "HR", "hazard ratio": "HR", "or": "OR", "odds ratio": "OR", "rr": "RR", "risk ratio": "RR",
          "relative risk": "RR", "irr": "IRR", "rate ratio": "IRR", "incidence rate ratio": "IRR",
          "rd": "RD", "ard": "RD", "risk difference": "RD", "absolute risk difference": "RD",
          "sir": "SIR", "smr": "SMR"}
DIFFERENCE = {"RD"}
VALUE_GAP = re.compile(r"^[\s,:;=\(\[]*(?:(?:of|was|is)\b)?[\s,:;=\(\[]*$")
CI_WORD = re.compile(r"(?:CI|[Cc]onfidence [Ii]nterval)[^0-9\-.]{0,12}(" + NUM + r")" + SEP + "(" + NUM + ")")
CI_BRACKET = re.compile(r"^\s*%?\s*(?:percentage points?)?\s*[\(\[]\s*(" + NUM + r")" + SEP + "(" + NUM + r")\s*%?\s*[\)\]]")
STOP = {"the", "of", "and", "or", "in", "with", "to", "a", "for", "vs", "versus", "risk", "incidence", "incident",
        "users", "use", "cancer", "cancers", "malignant", "neoplasm", "neoplasms", "at", "year", "years", "follow",
        "up", "first", "diagnosis", "any", "by", "on", "from", "all", "analysis", "main", "patients", "adults"}
CANCER = re.compile(r"cancer|carcinoma|neoplas|malignan|tumou?r|lymphoma|leuka?emia|myeloma|melanoma|sarcoma|"
                    r"\bHCC\b|\bORCs?\b|\bOACs?\b|MGUS|glioma|mesotheli|myelodysplastic", re.I)
NON_COMPARATIVE = re.compile(r"incidence rate$|^ir$|number needed|^nn[th]$|e-value|cumulative incidence|"
                             r"prevalence|proportion|percent|^n$|median|mean\b|absolute risk$|^rate$", re.I)
NO_SUBGROUP = re.compile(r"^(?:|none|no|n/?a|not applicable|overall|all|not reported|-+)$", re.I)
LENIENT_RANK = {"numbers_only": 4, "rounded": 3, "no_ci": 2, "conflict": 1}


# ---------- reading numbers ----------

def to_float(s):
    try:
        return float(str(s).replace(" ", ""))
    except (TypeError, ValueError):
        return None


def decimals(s):
    s = str(s).replace(" ", "")
    return len(s.split(".")[1]) if "." in s else 0


def family(measure):
    """'aHR' / 'adjusted hazard ratio' -> 'HR'; unknown wording -> None."""
    t = (measure or "").strip().lower()
    if not t:
        return None
    for name in sorted(FAMILY, key=len, reverse=True):
        if len(name) > 3 and name in t:
            return FAMILY[name]
    m = re.search(r"(?<![a-z])(?:a|adj|s|sd|c|w)?(irr|ard|sir|smr|hr|or|rr|rd)s?(?![a-z])", t)
    return FAMILY[m.group(1)] if m else None


def parse_effects(cell):
    """All effect estimates written in one gold cell.

    Returns (estimates, note). Each estimate: measure, family, value_s, lo_s, hi_s
    (as printed) and value, lo, hi (floats). note says why a cell gave nothing.
    """
    t = norm(cell or "").replace("\n", " ")
    if not t.strip():
        return [], "empty"
    marks = list(MEASURE.finditer(t))
    out, rejected = [], 0
    for k, m in enumerate(marks):
        seg = t[m.end(): marks[k + 1].start() if k + 1 < len(marks) else len(t)]
        pos, value_s = 0, None
        while True:
            n = re.search(NUM, seg[pos:])
            if not n:
                break
            start, end = pos + n.start(), pos + n.end()
            if re.match(r"\s*%\s*(?:CI|[Cc]onfidence)", seg[end:]):      # the 95 of "95% CI"
                skip = re.match(r"\s*%\s*(?:CI|[Cc]onfidence [Ii]nterval)\)?", seg[end:])
                seg = seg[:pos] + " " * (end + skip.end() - pos) + seg[end + skip.end():]
                continue
            if VALUE_GAP.match(seg[pos:start]):
                value_s = n.group(0).replace(" ", "")
            break
        if value_s is None:
            rejected += 1
            continue
        rest = seg[end:]
        ci = CI_BRACKET.match(rest) or CI_WORD.search(rest)
        lo_s, hi_s = (ci.group(1).replace(" ", ""), ci.group(2).replace(" ", "")) if ci else (None, None)
        if lo_s is not None and to_float(lo_s) > to_float(hi_s):
            lo_s, hi_s = hi_s, lo_s
        out.append({"measure": m.group(0), "family": family(m.group(0)), "value_s": value_s, "lo_s": lo_s,
                    "hi_s": hi_s, "value": to_float(value_s), "lo": to_float(lo_s), "hi": to_float(hi_s)})
    if out:
        return out, ""
    if rejected:
        return [], "measure_without_number"            # "HR not estimable"
    ci = CI_WORD.search(t)
    first = re.search(NUM, t)
    if ci and first and first.start() < ci.start():      # "0.82 (95% CI 0.74-0.90)" with no measure named
        lo_s, hi_s = ci.group(1).replace(" ", ""), ci.group(2).replace(" ", "")
        if to_float(lo_s) > to_float(hi_s):
            lo_s, hi_s = hi_s, lo_s
        v = first.group(0).replace(" ", "")
        return [{"measure": "", "family": None, "value_s": v, "lo_s": lo_s, "hi_s": hi_s,
                 "value": to_float(v), "lo": to_float(lo_s), "hi": to_float(hi_s)}], ""
    return [], "no_effect_measure"


# ---------- gold workbooks ----------

def cell_text(v):
    """Cell value as text. Struck-through runs (tracked deletions) are left out."""
    if v is None:
        return ""
    try:
        from openpyxl.cell.rich_text import CellRichText
    except ImportError:                                   # pragma: no cover
        CellRichText = ()
    if CellRichText and isinstance(v, CellRichText):
        parts = []
        for p in v:
            if isinstance(p, str):
                parts.append(p)
            elif not (p.font is not None and p.font.strike):
                parts.append(p.text)
        return "".join(parts).strip()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


_WORKBOOKS = {}


def _sheet_rows(path, sheet):
    import openpyxl
    if path not in _WORKBOOKS:
        _WORKBOOKS[path] = openpyxl.load_workbook(path, rich_text=True, data_only=True)
    wb = _WORKBOOKS[path]
    want = str(sheet).strip().lower()
    # the exact sheet name first; then a name that only adds letters to a PMID ("PMID 42117589")
    for same in (lambda title: title == want, lambda title: len(want) >= 7 and re.sub(r"\D", "", title) == want):
        for ws in wb.worksheets:
            if same(ws.title.strip().lower()):
                return [[cell_text(v) for v in row] for row in ws.iter_rows(min_row=1, max_row=60, values_only=True)]
    raise SystemExit(f"sheet {sheet!r} not found in {path}")


def load_gold(path, sheet, pmid, reader):
    rows = _sheet_rows(str(path), sheet)
    head = next((i for i, r in enumerate(rows[:6]) if any(re.match(r"claim\s*\d+", c, re.I) for c in r)), None)
    if head is None:
        raise SystemExit(f"no 'Claim N' header row in {path} [{sheet}]")
    lab = {}
    for r in rows[head + 1:]:
        if r and r[0]:
            lab.setdefault(r[0].strip().lower(), r)

    def get(prefix, i):
        for k, r in lab.items():
            if k.startswith(prefix):
                return r[i] if i < len(r) else ""
        return ""

    items, skipped = [], []
    for i, name in enumerate(rows[head]):
        if not re.match(r"claim\s*\d+", name, re.I):
            continue
        eff = get("effect results", i)
        base = {"reader": reader, "file": Path(path).name, "sheet": str(sheet), "claim_no": name.strip(), "pmid": pmid,
                "population": get("population", i), "subgroup": get("subgroup", i),
                "intervention": get("intervention", i), "comparator": get("comparator", i),
                "outcome": get("outcome", i), "role": get("analysis role", i), "window": get("follow up window", i),
                "source": get("source", i), "effect_text": eff}
        if not any(base[k] for k in ("population", "intervention", "outcome", "effect_text")):
            continue                                       # an unused column
        ests, note = parse_effects(eff)
        if not ests:
            skipped.append({**base, "why": note})
            continue
        for n, e in enumerate(ests):
            part = "" if len(ests) == 1 else "abcdefgh"[n]
            items.append({**base, **e, "part": part, "estimates_in_cell": len(ests)})
    return items, skipped


def tag(g):
    role, src = g["role"].lower(), g["source"].lower()
    g["is_sensitivity"] = "sensitiv" in role
    g["is_subgroup"] = bool(re.search(r"subgroup|stratif", role)) or not NO_SUBGROUP.match(g["subgroup"].strip())
    g["cancer_outcome"] = bool(CANCER.search(g["outcome"]))
    kinds = [name for name, pat in (("supplement", r"suppl|append|\betable|\befig|\bs\d+\b|online"), ("figure", r"fig"),
                                    ("table", r"table"), ("text", r"abstract|result|text|method|discussion"))
             if re.search(pat, src)]
    g["source_named"] = "+".join(kinds) or "unstated"
    return g


# ---------- pipeline claims and text ----------

def tokens(*parts):
    return set(re.findall(r"[a-z0-9]+", " ".join(p or "" for p in parts).lower())) - STOP


def load_pipeline(store, study_ids, which):
    store = Path(store)
    curated_dir = store / "curated_claims"
    curated = {f.stem for f in curated_dir.glob("*.json")} if curated_dir.is_dir() else None
    if which == "curated" and curated is None:
        raise SystemExit(f"{curated_dir} does not exist: run curation first or pass --claims verified")
    out = defaultdict(list)
    for f in sorted((store / "claims").glob("*.json")):
        c = json.loads(f.read_text(encoding="utf-8"))
        sid = c.get("study_id")
        if sid not in study_ids:
            continue
        check = (c.get("extraction_check") or {})
        if which == "curated" and c["claim_id"] not in curated:
            continue
        if which == "verified" and check.get("status") != "verified":
            continue
        fd = c.get("finding") or {}
        ci = fd.get("ci") if isinstance(fd.get("ci"), list) and len(fd.get("ci")) == 2 else [None, None]
        v, lo, hi = to_float(fd.get("value")), to_float(ci[0]), to_float(ci[1])
        if lo is not None and hi is not None and lo > hi:
            lo, hi = hi, lo
        ea = c.get("estimate_attributes") or {}
        lab = {k: ((c.get(k) or {}).get("label") or "") for k in ("population", "intervention", "comparator", "outcome")}
        effect = fd.get("effect") or ""
        out[sid].append({"claim_id": c["claim_id"], "effect": effect, "family": family(effect), "value": v, "lo": lo,
                         "hi": hi, "quote": (fd.get("quote") or "").replace("\n", " "), **lab,
                         "analysis_population": ea.get("analysis_population") or "",
                         "time_frame": ea.get("time_frame") or "",
                         "verification": check.get("status") or "", "verification_cause": check.get("cause") or "",
                         "in_curated": "" if curated is None else c["claim_id"] in curated,
                         "tok": tokens(lab["outcome"], lab["comparator"], lab["intervention"], lab["population"],
                                       ea.get("analysis_population"), ea.get("time_frame"))})
    return out


def extractor_text(fulltext_store, study, src):
    """The plain text the extract step chunks for this study, and how it was obtained."""
    store = Path(fulltext_store)
    sid = study["study_id"]
    if src:
        sys.path.insert(0, str(src))
    try:
        from living_evidence.tools.pipeline.extract_run import local_fulltext
        from living_evidence.tools.schema.mdio import read_node
        text = local_fulltext(store / "fulltext", sid, study=read_node(store / "studies" / f"{sid}.json"))
        if text:
            return norm(text), "pipeline"
    except Exception as exc:                                # fall back to a plain reading of the file
        note = f"fallback ({type(exc).__name__})"
    else:
        note = "fallback (pipeline found no usable local full text)"
    d = store / "fulltext" / "versions" / sid
    files = sorted(d.glob("*")) if d.is_dir() else []
    if not files:
        return "", "no_stored_text"
    if files[-1].suffix.lower() == ".pdf":
        import subprocess
        raw = subprocess.run(["pdftotext", "-layout", str(files[-1]), "-"], capture_output=True, text=True,
                             timeout=180).stdout
        return norm(raw), note
    return xml_to_text(files[-1].read_text(encoding="utf-8", errors="ignore")), note


def where_in_text(text, g):
    if not text:
        return "no_text"
    if g["lo"] is None:
        return "present" if has_num(text, g["value"]) or has_num(text, g["value"], True) else "absent"
    for pct in (False, True):
        sp = find_pair(text, g["lo"], g["hi"], pct)
        if sp:
            return "table" if text[max(0, sp[0] - 60): sp[1] + 60].count("|") >= 2 else "prose"
    return "absent"


# ---------- comparing and pairing ----------

def _same(a, b):
    return a is not None and b is not None and abs(a - b) < 1e-9


def _rounded_equal(gold_strings, pipe_numbers):
    """The same estimate printed at two precisions: all three numbers of the finer side
    round to the coarser side. The precision of a side is its most decimals, because a
    stored float loses trailing zeros (0.70 is stored as 0.7)."""
    dg = max(decimals(s) for s in gold_strings)
    dp = max(decimals(repr(x)) for x in pipe_numbers)
    if dg == dp:
        return False
    q = Decimal(1).scaleb(-min(dg, dp))
    as_dec = [(Decimal(s), Decimal(repr(x))) for s, x in zip(gold_strings, pipe_numbers)]
    return all(any(a.quantize(q, rounding=how) == b.quantize(q, rounding=how)
                   for how in (ROUND_HALF_UP, ROUND_HALF_EVEN)) for a, b in as_dec)


def relation(g, p):
    """(class, rescaled) for a gold estimate and a pipeline claim, or (None, False)."""
    if g["value"] is None or p["value"] is None:
        return None, False
    fam_g, fam_p = g["family"], p["family"]
    same_family = fam_g is not None and fam_g == fam_p
    family_clash = fam_g is not None and fam_p is not None and fam_g != fam_p
    scales = (1.0, 100.0, 0.01) if DIFFERENCE & {fam_g, fam_p} else (1.0,)
    for scale in scales:
        pv, plo, phi = (None if x is None else round(x * scale, 10) for x in (p["value"], p["lo"], p["hi"]))
        if phi is not None and plo is not None and plo > phi:
            plo, phi = phi, plo
        rescaled = scale != 1.0
        if g["lo"] is None:
            if _same(g["value"], pv):
                return ("strict" if same_family else "numbers_only"), rescaled
            continue
        if plo is None or phi is None:
            if _same(g["value"], pv) and not family_clash:
                return "no_ci", rescaled
            continue
        if _same(g["value"], pv) and _same(g["lo"], plo) and _same(g["hi"], phi):
            return ("strict" if same_family else "numbers_only"), rescaled
        if same_family and _rounded_equal((g["value_s"], g["lo_s"], g["hi_s"]), (pv, plo, phi)):
            return "rounded", rescaled
        if same_family and (_same(g["value"], pv) != (_same(g["lo"], plo) and _same(g["hi"], phi))):
            return "conflict", rescaled
    return None, False


def overlap(a, b):
    return len(a & b) / max(1, min(len(a), len(b))) if a and b else 0.0


def label_sim(g, p):
    go, po = tokens(g["outcome"]), tokens(p["outcome"])
    ga = tokens(g["outcome"], g["comparator"], g["intervention"], g["population"], g["subgroup"], g["window"])
    return 0.6 * overlap(go, po) + 0.4 * len(ga & p["tok"]) / max(1, len(ga | p["tok"]))


def _hungarian(cost):
    """Minimum-cost assignment on a square matrix; returns the column of each row."""
    n, inf = len(cost), float("inf")
    u, v, p, way = [0.0] * (n + 1), [0.0] * (n + 1), [0] * (n + 1), [0] * (n + 1)
    for i in range(1, n + 1):
        p[0], j0 = i, 0
        minv, used = [inf] * (n + 1), [False] * (n + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], inf, 0
            for j in range(1, n + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    cols = [0] * n
    for j in range(1, n + 1):
        cols[p[j] - 1] = j - 1
    return cols


def one_to_one(edges):
    """edges {(g, p): weight in [0, 1]} -> pairs: as many as possible, then the highest total weight."""
    by_g, by_p = defaultdict(set), defaultdict(set)
    for g, p in edges:
        by_g[g].add(p)
        by_p[p].add(g)
    pairs, seen = [], set()
    for start in by_g:
        if start in seen:
            continue
        gs, ps, stack = set(), set(), [("g", start)]
        while stack:                                       # one connected component at a time
            side, x = stack.pop()
            if side == "g" and x not in gs:
                gs.add(x)
                stack.extend(("p", y) for y in by_g[x])
            elif side == "p" and x not in ps:
                ps.add(x)
                stack.extend(("g", y) for y in by_p[x])
        seen |= gs
        gl, pl = sorted(gs), sorted(ps)
        n = max(len(gl), len(pl))
        cost = [[0.0] * n for _ in range(n)]
        for a, g in enumerate(gl):
            for b, p in enumerate(pl):
                if (g, p) in edges:
                    cost[a][b] = -(1000.0 + edges[(g, p)])
        for a, b in enumerate(_hungarian(cost)):
            if a < len(gl) and b < len(pl) and (gl[a], pl[b]) in edges:
                pairs.append((gl[a], pl[b]))
    return pairs


def match_paper(gold, pipe):
    """Returns status per gold index, status per pipeline index, and the pairs."""
    quant = [j for j, p in enumerate(pipe) if p["value"] is not None]
    rel = {(i, j): relation(g, pipe[j]) for i, g in enumerate(gold) for j in quant}
    strict = {k: label_sim(gold[k[0]], pipe[k[1]]) for k, (cls, _) in rel.items() if cls == "strict"}
    g_status, p_status, partner = {}, {}, {}
    for i, j in one_to_one(strict):
        g_status[i], p_status[j], partner[i] = "strict", "strict", j
    loose = []
    for (i, j), (cls, _) in rel.items():
        if cls in LENIENT_RANK and i not in g_status and j not in p_status:
            sim = label_sim(gold[i], pipe[j])
            if cls == "conflict" and overlap(tokens(gold[i]["outcome"]), tokens(pipe[j]["outcome"])) < 0.5:
                continue
            loose.append((LENIENT_RANK[cls], sim, i, j, cls))
    for _, _, i, j, cls in sorted(loose, reverse=True):
        if i not in g_status and j not in p_status:
            g_status[i], p_status[j], partner[i] = cls, cls, j
    for i in range(len(gold)):
        g_status.setdefault(i, "missed")
    for j in quant:
        if j in p_status:
            continue
        related = {rel[(i, j)][0] for i in range(len(gold))}
        if related & {"strict", "numbers_only", "rounded", "no_ci"}:
            p_status[j] = "repeat_of_gold"                  # the same estimate again, already paired elsewhere
        elif NON_COMPARATIVE.search(pipe[j]["effect"].strip()):
            p_status[j] = "non_comparative"
        else:
            p_status[j] = "not_in_gold"
    return g_status, p_status, partner, rel


# ---------- scoring ----------

def _in_text(g):
    return g["in_text"] in ("prose", "table", "present")


RULES = [
    ("all gold estimates", lambda g: True),
    ("numbers are in the extractor's text", _in_text),
    ("… and not a sensitivity analysis", lambda g: _in_text(g) and not g["is_sensitivity"]),
    ("… and a cancer outcome", lambda g: _in_text(g) and g["cancer_outcome"]),
    ("… and main analysis (no sensitivity, no subgroup)",
     lambda g: _in_text(g) and not g["is_sensitivity"] and not g["is_subgroup"]),
]


def prf(tp, n_gold, n_pipe):
    r = tp / n_gold if n_gold else None
    p = tp / n_pipe if n_pipe else None
    f = 2 * p * r / (p + r) if p and r else (0.0 if p is not None and r is not None else None)
    return {"tp": tp, "gold": n_gold, "pipeline": n_pipe, "precision": p, "recall": r, "f1": f}


def score(gold, pipe_status, partner):
    """Counts under each denominator rule for one paper (or pooled lists)."""
    out = {}
    for name, keep in RULES:
        inside = [g for g in gold if keep(g)]
        tp = sum(1 for g in inside if g["status"] == "strict")
        lenient = sum(1 for g in inside if g["status"] in ("strict", "numbers_only", "rounded"))
        # a pipeline claim paired with a gold estimate that this rule leaves out is not an error under it
        excused = sum(1 for g in gold if not keep(g) and g["status"] != "missed")
        n_pipe = sum(1 for s in pipe_status if s is not None) - excused
        out[name] = {**prf(tp, len(inside), n_pipe), "lenient_tp": lenient,
                     "lenient_recall": lenient / len(inside) if inside else None,
                     "lenient_precision": lenient / n_pipe if n_pipe else None}
    return out


def pct(x):
    return "  –  " if x is None else f"{x:5.0%}"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--store", required=True, help="store with claims/ and studies/")
    ap.add_argument("--set", required=True, help="name of a paper set in the sets file (dev, test)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--sets", default=str(HERE / "gold_sets.json"))
    ap.add_argument("--fulltext-store", help="store with fulltext/ (default: --store)")
    ap.add_argument("--src", help="path to the pipeline's src/ so its own text rendering is used")
    ap.add_argument("--claims", choices=("curated", "verified", "all"), default=None)
    ap.add_argument("--unblind-test", action="store_true",
                    help="required to score the test set: only after the extraction run is frozen")
    a = ap.parse_args(argv)

    sets = json.loads(Path(a.sets).read_text(encoding="utf-8"))
    if a.set not in sets["sets"]:
        raise SystemExit(f"unknown set {a.set!r}; available: {', '.join(sets['sets'])}")
    if sets["sets"][a.set].get("locked") and not a.unblind_test:
        raise SystemExit(f"the {a.set} set is locked: score it only after the extraction run is frozen "
                         f"(then pass --unblind-test)")
    papers = sets["sets"][a.set]["papers"]
    store, out_dir = Path(a.store), Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    which = a.claims or ("curated" if (store / "curated_claims").is_dir() else "verified")

    studies = {}
    for f in (store / "studies").glob("*.json"):
        s = json.loads(f.read_text(encoding="utf-8"))
        studies[str((s.get("identifiers") or {}).get("pmid"))] = s
    wanted = {studies[p["pmid"]]["study_id"] for p in papers if p["pmid"] in studies}
    pipeline = load_pipeline(store, wanted, which)

    gold_rows, pipe_rows, skipped_rows, per_paper = [], [], [], []
    pooled_gold, pooled_pipe, pooled_partner = [], [], {}
    for paper in papers:
        study = studies.get(paper["pmid"])
        if study is None:
            print(f"{paper['paper']}: PMID {paper['pmid']} is not in the store, skipped")
            continue
        sid = study["study_id"]
        text, text_from = extractor_text(a.fulltext_store or store, study, a.src)
        pipe = pipeline.get(sid, [])
        for reader in paper["gold"]:
            gold, skipped = load_gold(ROOT / reader["file"], reader["sheet"], paper["pmid"], reader["reader"])
            for g in gold:
                tag(g)
                g["in_text"] = where_in_text(text, g)
                g["paper"] = paper["paper"]
            g_status, p_status, partner, rel = match_paper(gold, pipe)
            for i, g in enumerate(gold):
                g["status"] = g_status[i]
                row = {k: g[k] for k in ("paper", "pmid", "reader", "file", "sheet", "claim_no", "part", "status",
                                         "in_text", "is_sensitivity", "is_subgroup", "cancer_outcome", "source_named",
                                         "measure", "value_s", "lo_s", "hi_s", "role", "source", "population",
                                         "subgroup", "intervention", "comparator", "outcome", "window", "effect_text")}
                if i in partner:
                    p = pipe[partner[i]]
                    row.update({"rescaled": rel[(i, partner[i])][1], "pipe_claim_id": p["claim_id"],
                                "pipe_effect": p["effect"], "pipe_value": p["value"], "pipe_ci_low": p["lo"],
                                "pipe_ci_high": p["hi"], "pipe_population": p["population"],
                                "pipe_intervention": p["intervention"], "pipe_comparator": p["comparator"],
                                "pipe_outcome": p["outcome"], "pipe_analysis_population": p["analysis_population"],
                                "pipe_time_frame": p["time_frame"], "pipe_verification": p["verification"],
                                "pipe_quote": p["quote"][:300]})
                gold_rows.append(row)
            for s in skipped:
                skipped_rows.append({"paper": paper["paper"], **{k: s[k] for k in ("pmid", "reader", "file", "sheet",
                                     "claim_no", "why", "outcome", "effect_text")}})
            statuses = [p_status.get(j) for j in range(len(pipe))]
            for j, p in enumerate(pipe):
                pipe_rows.append({"paper": paper["paper"], "pmid": paper["pmid"], "scored_against": reader["reader"],
                                  "status": statuses[j] or "narrative", **{k: p[k] for k in (
                                      "claim_id", "effect", "value", "lo", "hi", "population", "intervention",
                                      "comparator", "outcome", "analysis_population", "time_frame", "verification",
                                      "verification_cause", "in_curated")}, "quote": p["quote"][:300]})
            entry = {"paper": paper["paper"], "pmid": paper["pmid"], "reader": reader["reader"],
                     "reference": bool(reader.get("reference")), "text_from": text_from,
                     "gold_columns_without_estimate": len(skipped),
                     "gold_status": dict(Counter(g_status.values())),
                     "pipeline_status": dict(Counter(s or "narrative" for s in statuses)),
                     "rules": score(gold, statuses, partner)}
            per_paper.append(entry)
            if reader.get("reference"):
                pooled_gold += gold
                pooled_pipe += statuses

    def write(name, rows):
        if not rows:
            return
        fields = list(dict.fromkeys(k for r in rows for k in r))
        with open(out_dir / name, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)

    write("strict_gold_estimates.csv", gold_rows)
    write("strict_pipeline_claims.csv", pipe_rows)
    write("strict_gold_columns_without_estimate.csv", skipped_rows)
    pooled = score(pooled_gold, pooled_pipe, pooled_partner) if pooled_gold else {}
    json.dump({"set": a.set, "store": str(store), "claims": which, "papers": per_paper, "pooled_reference": pooled},
              open(out_dir / "strict_summary.json", "w"), indent=1, ensure_ascii=False)

    print(f"\nset: {a.set} | claims scored: {which} | store: {store}")
    print("paper  reader            | gold strict num-only rounded no-CI conflict missed | pipeline: strict repeat "
          "partial non-comp not-in-gold | P     R     F1   | text")
    for e in per_paper:
        gs, ps, r = Counter(e["gold_status"]), Counter(e["pipeline_status"]), e["rules"]["all gold estimates"]
        partial = sum(ps[k] for k in LENIENT_RANK)
        print(f"{e['paper']:6s} {e['reader'][:16]:16s}{'*' if e['reference'] else ' '}| {r['gold']:4d} {gs['strict']:6d} "
              f"{gs['numbers_only']:8d} {gs['rounded']:7d} {gs['no_ci']:5d} {gs['conflict']:8d} {gs['missed']:6d} | "
              f"{ps['strict']:16d} {ps['repeat_of_gold']:6d} {partial:7d} {ps['non_comparative']:8d} "
              f"{ps['not_in_gold']:11d} | {pct(r['precision'])} {pct(r['recall'])} {pct(r['f1'])} | {e['text_from']}")
    if pooled:
        print("\npooled over the reference readers (*), by denominator rule:")
        print(f"  {'rule':52s} gold   TP  recall  precision  F1    lenient recall")
        for name, r in pooled.items():
            print(f"  {name:52s} {r['gold']:4d} {r['tp']:4d}  {pct(r['recall'])}   {pct(r['precision'])}    "
                  f"{pct(r['f1'])}  {pct(r['lenient_recall'])}")
    if skipped_rows:
        print(f"\n{len(skipped_rows)} gold column(s) have no readable estimate "
              f"(see strict_gold_columns_without_estimate.csv): {dict(Counter(s['why'] for s in skipped_rows))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
