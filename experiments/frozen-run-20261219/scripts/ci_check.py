"""Mechanical check: does each claim's confidence interval really appear in the source?

usage: python3 -I ci_check.py <payload_dir> <out_dir> [claims_subdir]

For every claim with a complete CI, look for the two bounds written as a pair
("0.75-0.96", "0.75 to 0.96", "0.75, 0.96" ...) in, in this order:
  1. the finding quote, 2. the claim's evidence quotes, 3. the paper's full text
     (or the abstract when there is no full text).
A CI whose bounds never appear side by side in the source is flagged: that is the
signature of P0-14 (numbers from several results stitched into one interval).
Also checks that the point estimate sits next to the pair and lies inside it.
No model calls; reads JSON and XML only.
"""
import csv
import html
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

DASHES = "‐‑‒–—―−﹣－∼~"
SPACES = "          "
SEP = r"\s*%?\s*(?:-|to|,|;|and|/)\s*"


def norm(text):
    t = text or ""
    for ch in DASHES:
        t = t.replace(ch, "-")
    for ch in SPACES:
        t = t.replace(ch, " ")
    t = t.replace("·", ".").replace("∙", ".").replace("，", ",")
    t = t.replace("⋅", ".").replace("․", ".")
    return re.sub(r"[ \t]+", " ", t)


def xml_to_text(raw):
    if "<" not in raw[:2000]:
        return norm(raw)
    t = re.sub(r"</t[dh]>", " | ", raw)
    t = re.sub(r"</(tr|p|title|sec|caption|label|abstract)>", "\n", t)
    t = re.sub(r"<[^>]+>", "", t)
    return norm(html.unescape(t))


def forms(x, percent=False):
    """Ways the number x may be printed. Only exact representations (no rounding to fewer decimals)."""
    out = set()
    vals = [x * 100] if percent else [x]
    for v in vals:
        for d in range(0, 5):
            if abs(round(v, d) - v) < 1e-9:
                s = f"{v:.{d}f}"
                out.add(s)
                if s.startswith("0."):
                    out.add(s[1:])
                if s.startswith("-0."):
                    out.add("-" + s[2:])
    return out


def num_re(s):
    # PDF-derived text often prints negatives as "- 0.70": allow a space after the minus sign
    body = r"-\s?" + re.escape(s[1:]) if s.startswith("-") else re.escape(s)
    return r"(?<![\d.])" + body + r"(?!\d|\.\d)"


def find_pair(text, lo, hi, percent=False):
    """Return (start, end) of 'lo <sep> hi' in text, or None."""
    for a in forms(lo, percent):
        for b in forms(hi, percent):
            m = re.search(num_re(a) + SEP + num_re(b), text)
            if m:
                return m.span()
    return None


def has_num(text, x, percent=False):
    return any(re.search(num_re(s), text) for s in forms(x, percent))


def value_near(text, span, value, percent=False, window=90):
    if value is None or span is None:
        return None
    seg = text[max(0, span[0] - window): span[1] + 25]
    return has_num(seg, value, percent)


def to_f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def main():
    payload, out_dir = Path(sys.argv[1]), Path(sys.argv[2])
    sub = sys.argv[3] if len(sys.argv) > 3 else "curated_claims"
    out_dir.mkdir(parents=True, exist_ok=True)
    studies, source = {}, {}
    for f in (payload / "studies").glob("*.json"):
        s = json.loads(f.read_text(encoding="utf-8"))
        studies[s["study_id"]] = s

    def source_text(sid):
        if sid not in source:
            d = payload / "fulltext" / "versions" / sid
            files = sorted(d.glob("*")) if d.is_dir() else []
            if files and files[-1].suffix.lower() == ".pdf":
                txt = subprocess.run(["pdftotext", "-layout", str(files[-1]), "-"],
                                     capture_output=True, text=True, timeout=180).stdout
                source[sid] = ("fulltext_pdf", norm(txt))
            elif files:
                source[sid] = ("fulltext", xml_to_text(files[-1].read_text(encoding="utf-8", errors="ignore")))
            else:
                source[sid] = ("abstract", norm((studies.get(sid) or {}).get("body") or ""))
        return source[sid]

    rows, stat = [], Counter()
    for f in sorted((payload / sub).glob("*.json")):
        c = json.loads(f.read_text(encoding="utf-8"))
        fd = c.get("finding") or {}
        ci = fd.get("ci")
        if not (isinstance(ci, list) and len(ci) == 2):
            continue
        lo, hi, val = to_f(ci[0]), to_f(ci[1]), to_f(fd.get("value"))
        if lo is None or hi is None:
            continue
        if lo > hi:
            lo, hi = hi, lo
        sid = c["study_id"]
        quote = norm(fd.get("quote") or "")
        ev = norm(" || ".join((e.get("quote") or "") for e in (c.get("evidence") or []) if isinstance(e, dict)))
        kind, full = source_text(sid)
        where, pct, span_text, span = None, False, "", None
        for name, text in (("quote", quote), ("evidence", ev), (kind, full)):
            for percent in (False, True):
                sp = find_pair(text, lo, hi, percent)
                if sp:
                    where, pct, span_text, span = name, percent, text, sp
                    break
            if where:
                break
        near = value_near(span_text, span, val, pct) if where else None
        inside = None if val is None else (lo - 1e-9 <= val <= hi + 1e-9)
        if where:
            status = {"quote": "ok_pair_in_quote", "evidence": "ok_pair_in_evidence"}.get(where, f"pair_only_in_{where}")
            if val is not None and near is False:
                status += "_value_not_adjacent"
        else:
            lo_in = has_num(full, lo) or has_num(full, lo, True)
            hi_in = has_num(full, hi) or has_num(full, hi, True)
            status = "SUSPECT_bounds_never_paired" if (lo_in and hi_in) else "SUSPECT_bound_not_in_source"
        if val is None:
            status += "|no_point_estimate"
        if inside is False:
            status += "|point_outside_ci"
        stat[status] += 1
        ctx = span_text[max(0, span[0] - 110): span[1] + 40].replace("\n", " ") if span else ""
        rows.append({
            "status": status, "study_id": sid, "pmid": (studies.get(sid, {}).get("identifiers") or {}).get("pmid"),
            "claim_id": c.get("claim_id"), "effect": fd.get("effect"), "value": fd.get("value"), "ci_low": ci[0], "ci_high": ci[1],
            "matched_as_percent": pct if where else "", "source_kind": kind,
            "outcome": ((c.get("outcome") or {}).get("label") or "")[:120],
            "quote": (fd.get("quote") or "").replace("\n", " ")[:400], "where_found": ctx[:260],
            "verification": (c.get("extraction_check") or {}).get("status"),
        })
    rows.sort(key=lambda r: (not r["status"].startswith("SUSPECT"), r["status"], r["study_id"]))
    with open(out_dir / f"ci_check_{sub}.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)
    print(f"{sub}: claims with a CI: {len(rows)}")
    for k, v in stat.most_common():
        print(f"  {v:4d}  {k}")
    json.dump({"claims_with_ci": len(rows), "by_status": dict(stat)}, open(out_dir / f"ci_check_{sub}_summary.json", "w"), indent=1)


if __name__ == "__main__":
    main()
