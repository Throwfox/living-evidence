"""
Download full-text PDFs for TTE paper search results.

Saves files to:  <out_dir>/<sample_id>/<pmid>.pdf

Usage:
    python download_papers_tte.py --sample-id RSV_001 --pmids pmids.txt
    python download_papers_tte.py --sample-id RSV_001 --pmids results.csv --out-dir papers
    python download_papers_tte.py --sample-id RSV_001 --pmids results.csv --fail-file failed.txt
    python download_papers_tte.py --pmids tte_search_results.csv --per-sample-id --valid-only
"""
import argparse
import csv
import os
import sys
import time
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # find config.py next to this script
from config import UNPAYWALL_EMAIL


# ---------------------------------------------------------------------------
# DOI + PMCID resolution
# ---------------------------------------------------------------------------

def get_ids_from_pmids_batch(pmid_list: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    """Batch-resolve PMIDs → DOIs and PMCIDs via NCBI idconv (up to 50 at a time).

    Returns (pmid_to_doi, pmid_to_pmcid).
    """
    base_url = "https://www.ncbi.nlm.nih.gov/pmc/utils/idconv/v1.0/"
    params = {
        "tool": "tte_paper_search",
        "email": UNPAYWALL_EMAIL,
        "ids": ",".join(pmid_list),
        "format": "json",
    }
    pmid_to_doi: dict[str, str] = {}
    pmid_to_pmcid: dict[str, str] = {}
    try:
        r = requests.get(base_url, params=params, timeout=10)
        data = r.json()
        for rec in data.get("records", []):
            pmid = str(rec.get("pmid", ""))
            if rec.get("doi"):
                pmid_to_doi[pmid] = rec["doi"]
            if rec.get("pmcid"):
                pmid_to_pmcid[pmid] = rec["pmcid"]
    except Exception as e:
        print(f"  [idconv error] {e}")
    return pmid_to_doi, pmid_to_pmcid


def get_doi_from_pubmed_efetch(pmid: str) -> str | None:
    """Fallback DOI lookup via PubMed efetch XML (no Biopython required)."""
    try:
        url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
        r = requests.get(url, params={"db": "pubmed", "id": pmid, "retmode": "xml"}, timeout=15)
        if r.status_code != 200:
            return None
        root = ET.fromstring(r.content)
        for aid in root.findall(".//ArticleId"):
            if aid.get("IdType", "").lower() == "doi" and aid.text:
                return aid.text.strip()
    except Exception:
        pass
    return None


def resolve_ids(pmids: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    """Resolve all PMIDs to DOIs and PMCIDs.

    Returns (pmid_to_doi, pmid_to_pmcid).
    Uses batch idconv then per-PMID efetch fallback for missing DOIs.
    """
    pmid_to_doi: dict[str, str] = {}
    pmid_to_pmcid: dict[str, str] = {}

    print(f"Resolving DOIs/PMCIDs for {len(pmids)} PMIDs (idconv batch)…")
    for i in range(0, len(pmids), 50):
        batch = pmids[i : i + 50]
        dois, pmcids = get_ids_from_pmids_batch(batch)
        pmid_to_doi.update(dois)
        pmid_to_pmcid.update(pmcids)
        time.sleep(0.4)

    missing = [p for p in pmids if p not in pmid_to_doi]
    if missing:
        print(f"  efetch fallback for {len(missing)} missing DOIs…")
        for pmid in missing:
            doi = get_doi_from_pubmed_efetch(pmid)
            if doi:
                pmid_to_doi[pmid] = doi
            time.sleep(0.35)

    n_pmcid = sum(1 for p in pmids if p in pmid_to_pmcid)
    print(f"  Resolved: {len(pmid_to_doi)} DOIs, {n_pmcid} PMCIDs")
    return pmid_to_doi, pmid_to_pmcid


# ---------------------------------------------------------------------------
# PDF fetch helpers
# ---------------------------------------------------------------------------

def _fetch_bytes(url: str, headers: dict | None = None, timeout: int = 30):
    """GET url; return (body_bytes_or_None, is_valid_pdf)."""
    try:
        r = requests.get(url, headers=headers or {}, timeout=timeout, stream=True)
        r.raise_for_status()
        first = next(r.iter_content(chunk_size=1024), b"")
        rest = b"".join(r.iter_content(chunk_size=65536))
        body = first + rest
        return body, body.startswith(b"%PDF-")
    except Exception:
        return None, False


def _save(pmid: str, body: bytes, save_dir: str) -> bool:
    """Write <pmid>.pdf to save_dir."""
    os.makedirs(save_dir, exist_ok=True)
    pdf_path = os.path.join(save_dir, f"{pmid}.pdf")
    with open(pdf_path, "wb") as f:
        f.write(body)
    return True


# ---------------------------------------------------------------------------
# Download sources
# ---------------------------------------------------------------------------

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}


def download_unpaywall(doi: str, pmid: str, save_dir: str) -> bool:
    """Try Unpaywall OA PDF (legal open-access).

    Falls back to the landing page URL when url_for_pdf returns HTML.
    """
    url = f"https://api.unpaywall.org/v2/{doi}?email={UNPAYWALL_EMAIL}"
    try:
        r = requests.get(url, timeout=10)
        if r.status_code != 200:
            return False
        data = r.json()
        loc = data.get("best_oa_location") or {}

        for pdf_url in filter(None, [loc.get("url_for_pdf"), loc.get("url")]):
            body, is_pdf = _fetch_bytes(pdf_url, headers=_BROWSER_HEADERS, timeout=30)
            if is_pdf and body:
                return _save(pmid, body, save_dir)
    except Exception:
        pass
    return False


def download_europepmc(pmcid: str, pmid: str, save_dir: str) -> bool:
    """Try Europe PMC pdf=render URL (open-access PMC papers)."""
    url = f"https://europepmc.org/articles/{pmcid}?pdf=render"
    try:
        body, is_pdf = _fetch_bytes(url, headers=_BROWSER_HEADERS, timeout=40)
        if is_pdf and body:
            return _save(pmid, body, save_dir)
    except Exception:
        pass
    return False


def download_scihub(doi: str, pmid: str, save_dir: str, base: str = "https://sci-hub.ru") -> bool:
    """Fallback: Sci-Hub (use only where legally permitted)."""
    try:
        r = requests.get(f"{base}/{doi}", headers=_BROWSER_HEADERS, timeout=15)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")

        pdf_url = None
        meta = soup.find("meta", {"name": "citation_pdf_url"})
        if meta:
            pdf_url = meta.get("content")
        else:
            dl_div = soup.find("div", class_="download")
            if dl_div:
                a = dl_div.find("a")
                if a:
                    pdf_url = a.get("href", "")

        if not pdf_url:
            return False

        if pdf_url.startswith("//"):
            pdf_url = "https:" + pdf_url
        elif pdf_url.startswith("/"):
            pdf_url = base.rstrip("/") + pdf_url

        body, is_pdf = _fetch_bytes(pdf_url, headers=_BROWSER_HEADERS, timeout=30)
        if is_pdf and body:
            return _save(pmid, body, save_dir)
    except Exception:
        pass
    return False


# ---------------------------------------------------------------------------
# PMID list loading
# ---------------------------------------------------------------------------

def load_pmids(
    path: str,
    valid_only: bool = False,
) -> list[str]:
    """Load PMIDs from a plain-text file (one per line) or CSV with a 'pmid' column.

    When valid_only=True, only rows where the 'valid' column == '1' are included
    (CSV input only; ignored for plain-text files).
    """
    pmids: list[str] = []
    with open(path, encoding="utf-8") as f:
        sample = f.read(2048)
        f.seek(0)
        if "," in sample or "\t" in sample:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t")
            reader = csv.DictReader(f, dialect=dialect)
            pmid_col = next(
                (c for c in (reader.fieldnames or []) if c.strip().upper() == "PMID"),
                None,
            )
            valid_col = next(
                (c for c in (reader.fieldnames or []) if c.strip().upper() == "VALID"),
                None,
            ) if valid_only else None

            if pmid_col:
                for row in reader:
                    pid = row.get(pmid_col, "").strip()
                    if not pid:
                        continue
                    if valid_col and row.get(valid_col, "").strip() != "1":
                        continue
                    pmids.append(pid)

    if not pmids:
        with open(path, encoding="utf-8") as f:
            pmids = [ln.strip() for ln in f if ln.strip().isdigit()]
    return pmids


def load_pmids_per_sample(
    path: str,
    valid_only: bool = False,
) -> dict[str, list[str]]:
    """Load PMIDs grouped by sample_id from a CSV.

    Returns {sample_id: [pmid, …]}.
    """
    groups: dict[str, list[str]] = {}
    with open(path, encoding="utf-8") as f:
        sample = f.read(2048)
        f.seek(0)
        if "," not in sample and "\t" not in sample:
            raise ValueError("--per-sample-id requires a CSV input with sample_id and pmid columns")
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t")
        reader = csv.DictReader(f, dialect=dialect)

        pmid_col = next(
            (c for c in (reader.fieldnames or []) if c.strip().upper() == "PMID"), None
        )
        sid_col = next(
            (c for c in (reader.fieldnames or []) if c.strip().upper() == "SAMPLE_ID"), None
        )
        valid_col = next(
            (c for c in (reader.fieldnames or []) if c.strip().upper() == "VALID"), None
        ) if valid_only else None

        if not pmid_col:
            raise ValueError("CSV has no 'pmid' column")
        if not sid_col:
            raise ValueError("CSV has no 'sample_id' column")

        for row in reader:
            pid = row.get(pmid_col, "").strip()
            sid = row.get(sid_col, "").strip()
            if not pid or not sid:
                continue
            if valid_col and row.get(valid_col, "").strip() != "1":
                continue
            groups.setdefault(sid, []).append(pid)

    return groups


# ---------------------------------------------------------------------------
# Per-sample-id download
# ---------------------------------------------------------------------------

def download_sample(
    pmids: list[str],
    save_dir: str,
    fail_file: str,
    scihub_base: str,
) -> None:
    """Download PDFs for a list of PMIDs into save_dir."""
    os.makedirs(save_dir, exist_ok=True)

    existing = {f.replace(".pdf", "") for f in os.listdir(save_dir) if f.endswith(".pdf")}
    to_fetch = [pid for pid in pmids if pid not in existing]
    if existing:
        print(f"  Skipping {len(existing)} already downloaded.")
    if not to_fetch:
        print("  All PMIDs already downloaded.")
        return

    pmid_to_doi, pmid_to_pmcid = resolve_ids(to_fetch)

    failed: list[str] = []
    for pmid in to_fetch:
        doi = pmid_to_doi.get(pmid)
        pmcid = pmid_to_pmcid.get(pmid)
        label = f"PMID {pmid} (DOI:{doi or 'N/A'}, PMCID:{pmcid or 'N/A'})"
        print(f"  {label}… ", end="", flush=True)

        # 1. Unpaywall (open-access, legal)
        if doi and download_unpaywall(doi, pmid, save_dir):
            print("[Unpaywall OK]")
            time.sleep(0.5)
            continue

        # 2. Europe PMC (for papers with a PMCID)
        if pmcid and download_europepmc(pmcid, pmid, save_dir):
            print("[EuropePMC OK]")
            time.sleep(1)
            continue

        # 3. Sci-Hub fallback (use only where legally permitted)
        if doi and download_scihub(doi, pmid, save_dir, base=scihub_base):
            print("[Sci-Hub OK]")
            time.sleep(2)
            continue

        print("[FAILED]")
        failed.append(pmid)

    if failed:
        with open(fail_file, "w") as f:
            f.write("\n".join(failed))
        print(f"\n  {len(failed)} failed PMIDs → {fail_file}")
    else:
        print("\n  All PDFs downloaded successfully.")

    n_saved = sum(1 for fn in os.listdir(save_dir) if fn.endswith(".pdf"))
    print(f"  Total PDFs in {save_dir}/: {n_saved}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    p = argparse.ArgumentParser(
        description="Download TTE search PDFs into <out_dir>/<sample_id>/<pmid>.pdf"
    )
    p.add_argument("--sample-id", default=None, help="Sample/study identifier (subfolder name). Required unless --per-sample-id is set.")
    p.add_argument("--pmids", required=True, metavar="FILE", help="File with PMIDs (plain text or CSV with pmid column)")
    p.add_argument("--out-dir", default="papers", help="Root output folder (default: papers)")
    p.add_argument("--fail-file", default=None, help="File to write failed PMIDs (default: <out_dir>/<sample_id>/failed.txt)")
    p.add_argument("--scihub-base", default="https://sci-hub.ru", help="Sci-Hub mirror base URL")
    p.add_argument("--per-sample-id", action="store_true", help="Group downloads by sample_id column in CSV (one subfolder per sample)")
    p.add_argument("--valid-only", action="store_true", help="Only download rows where valid==1 (CSV input only)")
    args = p.parse_args()

    if args.per_sample_id:
        groups = load_pmids_per_sample(args.pmids, valid_only=args.valid_only)
        if not groups:
            print("No PMIDs found.")
            return
        total = sum(len(v) for v in groups.values())
        print(f"Loaded {total} PMIDs across {len(groups)} sample(s) → {args.out_dir}/")
        for sid, pmids in sorted(groups.items()):
            save_dir = os.path.join(args.out_dir, str(sid))
            fail_file = os.path.join(save_dir, "failed.txt")
            print(f"\n=== Sample {sid} ({len(pmids)} PMIDs) → {save_dir}/ ===")
            download_sample(pmids, save_dir, fail_file, args.scihub_base)
    else:
        if not args.sample_id:
            p.error("--sample-id is required unless --per-sample-id is set")
        save_dir = os.path.join(args.out_dir, args.sample_id)
        fail_file = args.fail_file or os.path.join(save_dir, "failed.txt")

        pmids = load_pmids(args.pmids, valid_only=args.valid_only)
        if not pmids:
            print(f"No PMIDs found in {args.pmids}")
            return
        print(f"Loaded {len(pmids)} PMIDs → saving to {save_dir}/")
        download_sample(pmids, save_dir, fail_file, args.scihub_base)


if __name__ == "__main__":
    main()
