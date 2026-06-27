"""EXTRACT runner: accepted studies -> Claim nodes.

For each accepted study, resolve full text (a local file dropped in the store's
fulltext/ dir, else PMC open-access XML), run the claim extractor, and write the
resulting Claim nodes to claims/, linking them from the study. Studies with no
full text are NOT extracted from the abstract — they are returned in
`needs_fulltext` so the caller can ask the user to download the PDF one by one
(the /lit-extract convention; no paywall auto-resolve). Extraction is fail-OPEN:
an ExtractorUnreachable leaves the study unextracted and flagged.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import json

from living_evidence.tools.extract.claims import (
    build_claims, build_synthesis, build_transparency)
from living_evidence.tools.extract.extractor import ClaimExtractor, ExtractorUnreachable
from living_evidence.tools.extract.verifier import ClaimVerifier, VerifierUnreachable
from living_evidence.tools.progress import _noop
from living_evidence.tools.review.identity import study_content_key
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Provenance, Verification
from living_evidence.tools.sources import pmc
from living_evidence.tools.state.ledger import SCHEMA_VERSION


def needs_reextract(study, has_fulltext: bool, force: bool = False) -> bool:
    """P5 re-extraction trigger. Re-extract a study only when it actually needs
    it: forced, never extracted (no claims), extracted under an older schema, or
    full text is now available while the prior extraction was abstract-only.
    Otherwise skip (already current) to save LLM calls."""
    if force or not study.claims:
        return True
    if study.extracted_schema_version != SCHEMA_VERSION:
        return True
    fetched = study.provenance.fetched if study.provenance else None
    if has_fulltext and fetched != "full-text":
        return True
    return False

_FULLTEXT_EXTS = (".xml", ".txt", ".md")


def local_fulltext(fulltext_dir: Path, study_id: str) -> str | None:
    for ext in _FULLTEXT_EXTS:
        f = fulltext_dir / f"{study_id}{ext}"
        if f.exists():
            raw = f.read_bytes()
            return pmc.jats_to_text(raw) if ext == ".xml" else raw.decode("utf-8", "replace")
    return None


def resolve_fulltext(study, fulltext_dir: Path, fetch, api_key, sleep=None):
    """Return (text, source, pmcid) where source is 'local'|'pmc'|None|'pmc_error'.

    Resolution order: a file the user dropped in fulltext/ (authoritative, covers
    manually downloaded PDFs converted to text) then PMC open-access XML. PMC raw
    JATS XML is persisted to fulltext/<id>.xml (the lossless artifact); the text
    returned to the extractor is a tables+captions-aware rendering. A transient
    PMC failure returns source='pmc_error' so the caller marks it 'retry', NOT
    'paywalled — request a PDF'. On a PMC hit, pmcid is the resolved PMC id so the
    caller can stamp it onto the study's identifiers (None otherwise).
    """
    local = local_fulltext(fulltext_dir, study.study_id)
    if local:
        return local, "local", None
    pmid = study.identifiers.get("pmid")
    if pmid and fetch is not None:
        kw = {} if sleep is None else {"sleep": sleep}
        try:
            xml, pmcid = pmc.fetch_pmc_xml(pmid, fetch=fetch, api_key=api_key, **kw)
        except pmc.PmcTransientError:
            return None, "pmc_error", None
        if xml:
            (fulltext_dir / f"{study.study_id}.xml").write_bytes(xml)  # lossless artifact
            text = pmc.jats_to_text(xml)
            if text:
                return text, "pmc", pmcid
    return None, None, None


def _verify_claim(claim, source_text, verifier):
    """Run the verifier over a built claim; stamp extraction_check and flag a
    mismatch/unsupported verdict for review. Fail-OPEN: verifier down -> mark
    'unverified', do not flag. Returns (claim, was_mismatched)."""
    try:
        v = verifier.verify(claim, source_text)
    except VerifierUnreachable as exc:
        check = Verification(status="unverified", note=f"verifier unreachable: {exc}")
        return claim.model_copy(update={"extraction_check": check}), False
    status = v.get("status", "unverified")
    sv = v.get("source_value")
    note = (v.get("reason") or "") + (f" | source: {sv}" if sv else "")
    upd = {"extraction_check": Verification(status=status, note=note.strip(" |"))}
    mismatched = status in ("mismatch", "unsupported")
    if mismatched:
        reasons = list(claim.review_reasons) + [f"verify: {status} — {note}".strip()]
        upd["needs_review"] = True
        upd["review_reasons"] = sorted(set(reasons))
    return claim.model_copy(update=upd), mismatched


def _link_claims_to_study(study_path: Path, claim_ids: list[str]) -> None:
    """Update the study node's `claims` list in place (preserving all other fields)."""
    data = json.loads(study_path.read_text(encoding="utf-8"))
    data["claims"] = claim_ids
    study_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                          encoding="utf-8")


def run_extract(store_dir: str | Path, extractor: ClaimExtractor,
                scope: str | None = None, fetch=None, api_key: str | None = None,
                sleep=None, verifier: "ClaimVerifier | None" = None,
                force_extract: bool = False, *,
                on_progress: Callable = _noop) -> dict:
    """Extract claims for every accepted study that has full text available.

    `sleep` (injectable; defaults to the pmc module's time.sleep) paces the PMC
    retry backoff — pass a no-op in tests. If `verifier` is provided, each built
    claim is checked against the source text and a `mismatch`/`unsupported`
    verdict flags it for review (folded into extract; `None` = no verification).
    """
    store = Path(store_dir)
    studies_dir = store / "studies"
    claims_dir = store / "claims"
    fulltext_dir = store / "fulltext"
    claims_dir.mkdir(parents=True, exist_ok=True)
    fulltext_dir.mkdir(parents=True, exist_ok=True)

    extracted = claims_written = flagged_claims = unreachable = verify_mismatches = 0
    skipped = 0
    needs_fulltext: list[dict] = []
    pmc_errors: list[dict] = []

    study_paths = sorted(studies_dir.glob("s_*.json"))
    on_progress({"phase": "extract", "i": 0, "n": len(study_paths)})
    for _k, study_path in enumerate(study_paths, 1):
        on_progress({"phase": "extract", "i": _k, "n": len(study_paths),
                     "item": study_path.stem})
        study = read_node(study_path)
        old_claim_ids = set(study.claims)  # for stale-claim prune after re-extract
        text, source, pmcid = resolve_fulltext(study, fulltext_dir, fetch, api_key, sleep=sleep)
        if text is None:
            entry = {"study_id": study.study_id, "pmid": study.identifiers.get("pmid"),
                     "doi": study.identifiers.get("doi"), "title": study.title}
            (pmc_errors if source == "pmc_error" else needs_fulltext).append(entry)
            continue
        if pmcid and "pmcid" not in study.identifiers:
            study = study.model_copy(update={"identifiers": {**study.identifiers, "pmcid": pmcid}})
            write_node(study, study_path)
        # P5 re-extraction trigger: skip a study already extracted at the current
        # schema with full text (cheap re-runs). resolve_fulltext above reads the
        # persisted local XML, so a skip costs no network on a second pass.
        if not needs_reextract(study, has_fulltext=True, force=force_extract):
            skipped += 1
            continue
        # PMC raw XML is persisted in resolve_fulltext (fulltext/<id>.xml); local
        # files are already on disk. Nothing extra to write here.
        try:
            drafts = extractor.extract(text, scope, study.title, study_type=study.study_type)
        except ExtractorUnreachable:
            unreachable += 1
            continue
        claims = build_claims(study.study_id, drafts, fetched="full-text",
                              study_key=study_content_key(study.identifiers),
                              study_type=study.study_type, pub_types=study.pub_types)
        synthesis = build_synthesis(drafts)
        if synthesis is not None:
            study = study.model_copy(update={"synthesis": synthesis})
            write_node(study, study_path)
        transparency = build_transparency(drafts)
        if transparency is not None:
            study = study.model_copy(update={"transparency": transparency})
            write_node(study, study_path)
        for c in claims:
            if verifier is not None:
                c, mismatched = _verify_claim(c, text, verifier)
                verify_mismatches += int(mismatched)
            write_node(c, claims_dir / f"{c.claim_id}.json")
            claims_written += 1
            if c.needs_review:
                flagged_claims += 1
        new_ids = [c.claim_id for c in claims]
        # Prune this study's superseded claim files: a re-extract whose facet
        # labels drifted produces new claim_ids, orphaning the old files. The
        # study's current claim set is authoritative; delete the rest.
        for stale_id in old_claim_ids - set(new_ids):
            (claims_dir / f"{stale_id}.json").unlink(missing_ok=True)
        # P5 versioning: stamp the extraction schema + study-level full-text
        # provenance (so the re-extract trigger can tell a re-run is current and
        # skip it — claims carry their own provenance; the Study did not before),
        # and bump the study version when the claim set actually changed.
        upd = {"extracted_schema_version": SCHEMA_VERSION,
               "provenance": Provenance(fetched="full-text")}
        if set(new_ids) != old_claim_ids:
            upd["version"] = study.version + 1
        study = study.model_copy(update=upd)
        write_node(study, study_path)
        _link_claims_to_study(study_path, new_ids)
        extracted += 1

    return {"studies_extracted": extracted, "claims": claims_written,
            "flagged_claims": flagged_claims, "verify_mismatches": verify_mismatches,
            "extractor_unreachable": unreachable, "skipped": skipped,
            "needs_fulltext": needs_fulltext, "pmc_errors": pmc_errors}
