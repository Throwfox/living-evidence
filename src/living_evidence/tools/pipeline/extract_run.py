"""EXTRACT runner: accepted studies -> Claim nodes.

For each accepted study, resolve full text (local, then PMC, then licensed DOI
open access), verify source identity before extraction, run the extractor, and write the
resulting Claim nodes to claims/, linking them from the study. Studies with no
full text are NOT extracted from the abstract — they are returned in
`needs_fulltext` with auditable recovery routes. Acquisition can also run without
invoking an extractor through ``run_acquire_fulltext``.
Extraction is fail-OPEN:
an ExtractorUnreachable leaves the study unextracted and flagged.
"""
from __future__ import annotations

from datetime import datetime, timezone
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, NamedTuple
import time
from uuid import uuid4

import hashlib
import json
import re
import threading
from collections import Counter

from living_evidence.tools.extract.figure_text import transcription_text
from living_evidence.tools.extract.claims import (
    build_claims, build_synthesis, build_transparency, printed_value_has,
    source_disagreement)
from living_evidence.tools.claim_policy import (
    default_verification_cause, disposition_counts, verification_cause_valid,
)
from living_evidence.tools.claims.curation import active_claims_dir
from living_evidence.tools.claims.added import put_back_added
from living_evidence.tools.claims.repeats_store import forget_study, set_repeats_aside
from living_evidence.tools.claims.hierarchy import build_hierarchy_nodes, hierarchy_integrity
from living_evidence.tools.audit import start_run, text_reference, write_artifact
from living_evidence.tools.extract.chunks import (
    finish_redo, interval_printed, mark_chunk_checkpoints_failed, start_redo)
from living_evidence.tools.extract.extractor import ClaimExtractor, ExtractorUnreachable
from living_evidence.tools.extract.verifier import ClaimVerifier, VerifierUnreachable
from living_evidence.tools.fidelity.judge import FidelityJudge
from living_evidence.tools.file_memory import content_digest, made_from, remembered, shared_node
from living_evidence.tools.ingest.pdf import IngestError, pdf_bytes_to_text
from living_evidence.tools.ingest.pdf_structure import STRUCTURE_VERSION, pdf_structured_text
from living_evidence.tools.parallel import copy_for_worker, side_by_side
from living_evidence.tools.progress import _noop
from living_evidence.tools.review.identity import study_content_key
from living_evidence.tools.review.overlay import Overlay, apply_to_claim
from living_evidence.tools.review.reviews_io import reviews_path
from living_evidence.tools.schema.mdio import node_text, read_node, write_node
from living_evidence.tools.schema.models import Provenance, Verification
from living_evidence.tools.sources import doi_oa, openalex_oa, pmc, pmc_cloud
from living_evidence.tools.sources.fulltext_identity import (
    check_identity, jats_metadata, text_metadata,
)
from living_evidence.tools.sources.fulltext_status import update_fulltext_status
from living_evidence.tools.state.ledger import SCHEMA_VERSION


KEPT_OUTDATED = "kept: extracted with an earlier version or recipe"


def extraction_decision(study, *, has_fulltext: bool, source_changed: bool = False,
                        recipe_current: bool = True, force: bool = False,
                        reextract_outdated: bool = False) -> tuple[bool, str]:
    """Should this study be extracted now, and why. The real run and the dry
    run both use this, so a dry run cannot disagree with what a run would do.

    Extraction costs money, so a study is extracted only when there is
    something new to read or the user asks:
      - it has never been extracted, or its last extraction was incomplete;
      - its full text is new or changed, or only the abstract was read before;
      - `force` (set by the caller, or by a change of protocol).
    A study whose schema version or recipe (models, prompts, chunking) differs
    from the current one is kept as it is. Upgrading the software or editing
    the model settings must never pay for a whole store again by itself;
    `reextract_outdated` is the explicit way to ask for that.
    """
    if force:
        return True, "forced"
    coverage = getattr(study, "extraction_coverage", None)
    status = coverage.get("coverage_status") if isinstance(coverage, dict) else None
    # A completed extraction that found nothing is still an extraction: without
    # this, a study with no findings in scope would be paid for on every run.
    extracted_before = bool(study.claims) or (
        status == "complete" and study.extracted_schema_version is not None)
    if not extracted_before:
        return True, "not extracted yet"
    if status in {"partial", "failed"}:
        return True, "previous extraction incomplete"
    if source_changed:
        return True, "full text is new or changed"
    fetched = study.provenance.fetched if study.provenance else None
    if has_fulltext and fetched != "full-text":
        return True, "full text now available"
    if study.extracted_schema_version != SCHEMA_VERSION or not recipe_current:
        if reextract_outdated:
            return True, "extracted with an earlier version or recipe"
        return False, KEPT_OUTDATED
    return False, "up to date"


def source_text_changed(previous_coverage: dict | None, source_text_sha256: str | None) -> bool:
    """True only when a hash was recorded at the last extraction and differs now.
    A store written before hashes were recorded gives no evidence of a change."""
    recorded = (previous_coverage or {}).get("source_text_sha256")
    return recorded is not None and recorded != source_text_sha256


def claims_signature(extraction_signature: str | None, *, numeric_claims_only: bool) -> str | None:
    """The extractor's recipe signature with the run's claim filter folded in.

    Unchanged when no filter is on, so a store extracted before the option
    existed stays current. With the filter, claims stored without it (or the
    other way round) count as made with another recipe.
    """
    if extraction_signature is None or not numeric_claims_only:
        return extraction_signature
    return hashlib.sha256(f"{extraction_signature}|claims:numeric-only-v3".encode()).hexdigest()


def draft_has_number(draft: Any) -> bool:
    """True when a draft's finding carries a numeric value (an estimate, a rate,
    a count). A result given in words only has none."""
    finding = draft.get("finding") if isinstance(draft, dict) else None
    value = finding.get("value") if isinstance(finding, dict) else None
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def draft_number_is_unnamed(draft: Any) -> bool:
    """True when a draft has a number but neither a measure ("effect") nor an
    interval: nothing says what the number is. In the 2026-12 stores (about 2,700
    numeric claims) every such claim was a descriptive figure, e.g. one cancer's
    share of the whole cohort ("renal: n = 128, 0.1%"), never a comparison."""
    if not draft_has_number(draft):
        return False
    finding = draft["finding"]
    effect = finding.get("effect")
    ci = finding.get("ci")
    has_ci = isinstance(ci, (list, tuple)) and any(
        isinstance(x, (int, float)) and not isinstance(x, bool) for x in ci)
    return not (isinstance(effect, str) and effect.strip()) and not has_ci


# A measure that belongs to one group: its share, count or rate of an outcome.
_ONE_GROUP_MEASURE = re.compile(
    r"\b(cumulative incidence|incidence|crude incidence|prevalence|proportion|percentage|"
    r"event counts?|events|counts?|absolute risk|IR|survival rate|mortality rate)\b", re.I)
# Words that make it a comparison of groups after all (a rate ratio, a risk difference).
_COMPARISON_MEASURE = re.compile(
    r"ratio|difference|reduction|relative|number needed|\b(a|s)?HR\b|\bOR\b|\bRR\b|\bRD\b|"
    r"\bIRR\b|\bNN[TH]\b|\bversus\b|\bvs\b", re.I)
_NO_COMPARATOR = {"", "none", "n/a", "na", "not applicable", "(unspecified)", "unspecified", "no comparator"}


def draft_is_one_group_value(draft: Any) -> bool:
    """True when a draft of a study that compares groups (it names a comparator)
    has a number whose measure belongs to one group, such as "Cumulative
    incidence" or "event count", not an effect estimate comparing the groups. The
    team's codebook keeps such numbers as cells of a claim, not as claims; the
    extractor and the judge are told the same, this catches what they let through.
    A measure name with ratio or difference in it is a comparison and is kept, and
    so is a measure the pattern does not know."""
    if not draft_has_number(draft):
        return False
    comparator = draft.get("comparator")
    label = comparator.get("label") if isinstance(comparator, dict) else None
    if not isinstance(label, str) or label.strip().lower() in _NO_COMPARATOR:
        return False
    effect = draft["finding"].get("effect")
    if not isinstance(effect, str):
        return False
    return bool(_ONE_GROUP_MEASURE.search(effect)) and not _COMPARISON_MEASURE.search(effect)


def recipe_is_current(previous_coverage: dict | None, extraction_signature: str | None) -> bool:
    """True when the study was extracted with the recipe now configured. A study
    with no recorded recipe (an older store) is not known to be current."""
    if extraction_signature is None:  # this extractor does not describe its recipe
        return True
    return (previous_coverage or {}).get("extraction_signature") == extraction_signature


_FULLTEXT_EXTS = (".xml", ".txt", ".md", ".pdf")


@dataclass
class FulltextResolution:
    text: str | None
    source: str | None
    pmcid: str | None = None
    source_path: Path | None = None
    disposition: str = "not_found"
    attempts: list[dict[str, Any]] = field(default_factory=list)
    newly_acquired: bool = False
    requires_reextract: bool = False


def _read_fulltext(path: Path) -> str:
    raw = path.read_bytes()
    suffix = path.suffix.lower()
    if suffix == ".xml":
        text = made_from(raw, pmc.jats_to_text, "jats text")
    elif suffix == ".pdf":
        # Headings and table rows where they can be rebuilt (see pdf_structure),
        # the PDF's plain page text otherwise.
        text = _structured_pdf_text(_fulltext_root(path), raw)
        if text is None:
            text = made_from(raw, pdf_bytes_to_text, "pdf text")
    else:
        text = raw.decode("utf-8", "replace")
        # The text made from a PDF a user uploaded: the PDF is kept beside it,
        # and its tables are rebuilt from there like any other PDF's.
        uploaded = _uploaded_pdf_of(path)
        if uploaded is not None:
            try:
                text = _structured_pdf_text(_fulltext_root(path), uploaded.read_bytes()) or text
            except OSError:
                pass
    # What the figure-reading step copied from this file's figure and table
    # images follows the paper's own text, so every later step can read it.
    figures = transcription_text(path, raw)
    return f"{text}\n\n{figures}" if figures else text


def _fulltext_root(path: Path) -> Path:
    """fulltext/ for a file under fulltext/versions/<study id>/ or directly in fulltext/."""
    return path.parent.parent.parent if path.parent.parent.name == "versions" else path.parent


def _uploaded_pdf_of(path: Path) -> Path | None:
    if path.parent.parent.name != "versions":
        return None
    return uploaded_pdf_path(path.parent.parent.parent, path.parent.name, path)


def _structured_pdf_text(fulltext_dir: Path, pdf_raw: bytes) -> str | None:
    """A PDF's text with headings and table rows, or None when it cannot be
    made. The result is kept in fulltext/structured/ under the PDF's hash and
    the converter version, so a run reads the same text every time and the file
    is the record of what the extractor was given."""
    digest = hashlib.sha256(pdf_raw).hexdigest()
    target = fulltext_dir / "structured" / f"{digest}.{STRUCTURE_VERSION}.txt"
    try:
        return target.read_text(encoding="utf-8")
    except OSError:
        pass
    made = pdf_structured_text(pdf_raw)
    if made is None:
        return None
    text, details = made
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(target)
        target.with_suffix(".json").write_text(
            json.dumps(details, indent=1, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass                        # a read-only store still gets the text
    return text


def _load_fulltext_index(fulltext_dir: Path) -> dict:
    path = fulltext_dir / "index.json"
    if not path.exists():
        return {}
    try:
        value = _read_index(path)
        return dict(value) if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _read_index(path: Path):
    return remembered(path, lambda p: json.loads(p.read_text(encoding="utf-8")), "fulltext index")


def _fulltext_index_error(fulltext_dir: Path) -> str | None:
    path = fulltext_dir / "index.json"
    if not path.exists():
        return None
    try:
        value = _read_index(path)
    except (OSError, ValueError) as exc:
        return f"fulltext_index_unreadable: {exc}"
    if not isinstance(value, dict):
        return "fulltext_index_invalid: root must be an object"
    return None


def _indexed_entry(fulltext_dir: Path, study_id: str) -> dict:
    entry = _load_fulltext_index(fulltext_dir).get(study_id)
    return entry if isinstance(entry, dict) else {}


def _confirmed(fulltext_dir: Path, study_id: str) -> bool:
    """Whether a person said that the uploaded PDF is this study's paper."""
    match = _indexed_entry(fulltext_dir, study_id).get("identity_match")
    return isinstance(match, dict) and match.get("confirmed") is True


def _indexed_location(fulltext_dir: Path, study_id: str
                      ) -> tuple[Path | None, str | None, bool]:
    index = _load_fulltext_index(fulltext_dir)
    if study_id not in index:
        return None, None, False
    entry = index.get(study_id)
    if not isinstance(entry, dict):
        return None, "index_entry_invalid", True
    rel = entry.get("active_path")
    if not isinstance(rel, str) or not rel.strip():
        return None, "active_path_missing", True
    root = fulltext_dir.resolve()
    try:
        candidate = (fulltext_dir / rel).resolve()
    except (OSError, RuntimeError) as exc:
        return None, f"active_path_unresolvable: {exc}", True
    if not candidate.is_relative_to(root):
        return None, "active_path_outside_fulltext", True
    if not candidate.is_file():
        return None, "active_path_missing_file", True
    return candidate, None, True


def _indexed_path(fulltext_dir: Path, study_id: str) -> Path | None:
    path, _, _ = _indexed_location(fulltext_dir, study_id)
    return path


def _index_hash_check(fulltext_dir: Path, study_id: str,
                      path: Path) -> dict[str, Any] | None:
    """Return mismatch details for an indexed immutable source, else None."""
    entry = _indexed_entry(fulltext_dir, study_id)
    expected = entry.get("sha256")
    try:
        actual = content_digest(path).hex()
    except OSError as exc:
        return {"error": f"content_hash_unreadable: {exc}",
                "expected_sha256": expected, "actual_sha256": None}
    if not expected:
        return {"error": "content_hash_missing", "expected_sha256": None,
                "actual_sha256": actual}
    if expected != actual:
        return {"error": "content_hash_mismatch", "expected_sha256": expected,
                "actual_sha256": actual}
    source_rel = entry.get("source_path")
    source_expected = entry.get("source_sha256")
    if source_rel is None and source_expected is None:
        return None
    if not isinstance(source_rel, str) or not source_rel or not source_expected:
        return {"error": "source_hash_metadata_incomplete",
                "expected_source_sha256": source_expected,
                "actual_source_sha256": None}
    root = fulltext_dir.resolve()
    try:
        source = (fulltext_dir / source_rel).resolve()
    except (OSError, RuntimeError) as exc:
        return {"error": f"source_path_unresolvable: {exc}",
                "expected_source_sha256": source_expected,
                "actual_source_sha256": None}
    if not source.is_relative_to(root):
        return {"error": "source_path_outside_fulltext",
                "expected_source_sha256": source_expected,
                "actual_source_sha256": None}
    try:
        source_actual = content_digest(source).hex()
    except OSError as exc:
        return {"error": f"source_content_unreadable: {exc}",
                "expected_source_sha256": source_expected,
                "actual_source_sha256": None}
    if source_actual != source_expected:
        return {"error": "source_content_hash_mismatch",
                "expected_source_sha256": source_expected,
                "actual_source_sha256": source_actual}
    return None


def _write_fulltext_index(fulltext_dir: Path, index: dict) -> None:
    target = fulltext_dir / "index.json"
    temporary = fulltext_dir / f".index-{uuid4().hex}.tmp"
    try:
        write_artifact(temporary, index)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def _candidate_paths(fulltext_dir: Path, study_id: str) -> list[Path]:
    indexed, _, has_entry = _indexed_location(fulltext_dir, study_id)
    if indexed is not None:
        return [indexed]
    if has_entry:
        return []
    paths: list[Path] = []
    for ext in _FULLTEXT_EXTS:
        legacy = fulltext_dir / f"{study_id}{ext}"
        if legacy.is_file() and legacy not in paths:
            paths.append(legacy)
    return paths


def local_fulltext(fulltext_dir: Path, study_id: str, *, study=None) -> str | None:
    """Read the active version, or a legacy study-named file.

    Identity enforcement is performed by :func:`resolve_fulltext`, which has the
    Study metadata needed for comparison.  This compatibility helper is also
    used by the review UI after a document has already been resolved.
    """
    if _fulltext_index_error(fulltext_dir):
        return None
    indexed = _indexed_path(fulltext_dir, study_id)
    for path in _candidate_paths(fulltext_dir, study_id):
        if path == indexed and _index_hash_check(fulltext_dir, study_id, path):
            continue
        try:
            text = _read_fulltext(path)
        except (OSError, IngestError):
            continue
        if study is not None:
            automated = path.suffix.lower() in {".xml", ".pdf"} or path == indexed
            if not check_identity(
                    study, _metadata_for(path, text), automated=automated,
                    confirmed=path == indexed and _confirmed(fulltext_dir, study_id))["extraction_allowed"]:
                continue
        return text
    return None


def local_fulltext_path(fulltext_dir: Path, study_id: str, *, study=None) -> Path | None:
    """The file `local_fulltext` reads for this Study, or None."""
    if _fulltext_index_error(fulltext_dir):
        return None
    indexed = _indexed_path(fulltext_dir, study_id)
    for path in _candidate_paths(fulltext_dir, study_id):
        if path == indexed and _index_hash_check(fulltext_dir, study_id, path):
            continue
        try:
            text = _read_fulltext(path)
        except (OSError, IngestError):
            continue
        if study is not None:
            automated = path.suffix.lower() in {".xml", ".pdf"} or path == indexed
            if not check_identity(
                    study, _metadata_for(path, text), automated=automated,
                    confirmed=path == indexed and _confirmed(fulltext_dir, study_id))["extraction_allowed"]:
                continue
        return path
    return None


def uploaded_pdf_path(fulltext_dir: Path, study_id: str, path: Path) -> Path | None:
    """The PDF a user uploaded for this Study, when `path` is the text that was
    made from it; None for any other full text.

    Filing an uploaded PDF stores its text as the active version and keeps the
    PDF under ingest/processed/, with both hashes in the index. The figure-reading
    step needs the PDF itself: the pictures are not in the text.
    """
    indexed = _indexed_path(fulltext_dir, study_id)
    if indexed is None or indexed != path.resolve():
        return None
    relative = _indexed_entry(fulltext_dir, study_id).get("source_path")
    if not isinstance(relative, str) or not relative.lower().endswith(".pdf"):
        return None
    if _index_hash_check(fulltext_dir, study_id, indexed):  # text or PDF changed since filing
        return None
    source = (fulltext_dir / relative).resolve()
    return source if source.is_file() else None


def fulltext_source_expected(fulltext_dir: Path, study_id: str) -> bool:
    """Whether persisted state says a full-text source exists for this Study.

    This remains true when that source is now unreadable or invalid, allowing
    review surfaces to show an integrity warning instead of silently replacing
    the evidence with the abstract.
    """
    if _fulltext_index_error(fulltext_dir):
        return (fulltext_dir / "index.json").exists()
    if study_id in _load_fulltext_index(fulltext_dir):
        return True
    return bool(_candidate_paths(fulltext_dir, study_id))


def _promote_version(fulltext_dir: Path, study_id: str, run_id: str,
                     suffix: str, raw: bytes, entry: dict[str, Any]) -> Path:
    """Save an immutable version and advance the small active-file index."""
    version_dir = fulltext_dir / "versions" / study_id
    version_dir.mkdir(parents=True, exist_ok=True)
    path = version_dir / f"{run_id}{suffix}"
    counter = 1
    while path.exists():
        path = version_dir / f"{run_id}-{counter}{suffix}"
        counter += 1
    created = False
    try:
        path.write_bytes(raw)
        created = True
        index = _load_fulltext_index(fulltext_dir)
        index[study_id] = {
            **entry,
            "active_path": path.relative_to(fulltext_dir).as_posix(),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "extraction_pending": True,
        }
        _write_fulltext_index(fulltext_dir, index)
    except OSError:
        if created:
            path.unlink(missing_ok=True)
        raise
    return path


def _mark_fulltext_extracted(fulltext_dir: Path, study_id: str,
                             source_path: Path, run_id: str) -> None:
    """Clear a promoted source's pending flag only after claims are persisted."""
    index = _load_fulltext_index(fulltext_dir)
    entry = index.get(study_id)
    if not isinstance(entry, dict):
        return
    try:
        active = (fulltext_dir / entry.get("active_path", "")).resolve()
    except (OSError, RuntimeError):
        return
    if active != source_path.resolve():
        return
    index[study_id] = {**entry, "extraction_pending": False,
                       "extracted_run_id": run_id}
    _write_fulltext_index(fulltext_dir, index)


_SOURCE_IDENTITY_REASON = "source identity invalid; prior claims quarantined"


def _has_invalid_local_source(resolution: FulltextResolution) -> bool:
    return any(
        attempt.get("source") == "local" and attempt.get("automated") is True and
        attempt.get("disposition") in {
            "identity_mismatch", "identity_ambiguous", "invalid_fulltext"}
        for attempt in resolution.attempts
    )


def _claim_file_study_id(path: Path) -> str | None:
    """Read only the ownership field needed for safe claim-file removal.

    A stale or cross-linked claim can point at another study.  Never use the
    linking study alone as authority to remove a shared path; malformed files
    are likewise preserved for manual integrity repair.
    """
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    owner = value.get("study_id") if isinstance(value, dict) else None
    return owner if isinstance(owner, str) and owner else None


def _unlink_claim_if_owned(path: Path, study_id: str) -> bool:
    if not path.is_file() or _claim_file_study_id(path) != study_id:
        return False
    path.unlink()
    return True


def _quarantine_prior_claims(study, study_path: Path, claims_dir: Path,
                             run_dir: Path) -> tuple[Any, list[str]]:
    """Remove this study's rejected-source claims, preserving lossless copies.

    Links can themselves be corrupt.  A claim owned by another study (or whose
    ownership cannot be read) is detached from this study but never deleted.
    """
    claim_ids = list(study.claims)
    if not claim_ids:
        return study, []
    target = run_dir / "quarantine" / "source-identity" / study.study_id
    target.mkdir(parents=True, exist_ok=True)
    manifest = []
    quarantined: list[str] = []
    for claim_id in claim_ids:
        source = claims_dir / f"{claim_id}.json"
        if source.is_file():
            owner = _claim_file_study_id(source)
            if owner != study.study_id:
                manifest.append({
                    "claim_id": claim_id, "saved_path": None,
                    "original_path": str(source),
                    "ownership_mismatch": owner is not None,
                    "ownership_unverified": owner is None,
                    "actual_study_id": owner,
                })
                continue
            try:
                raw = source.read_bytes()
                saved = target / source.name
                saved.write_bytes(raw)
            except OSError as exc:
                manifest.append({
                    "claim_id": claim_id, "saved_path": None,
                    "original_path": str(source),
                    "ownership_unverified": True, "error": str(exc),
                })
                continue
            manifest.append({"claim_id": claim_id, "saved_path": str(saved),
                             "original_path": str(source),
                             "actual_study_id": owner})
            quarantined.append(claim_id)
        else:
            manifest.append({"claim_id": claim_id, "saved_path": None,
                             "original_path": str(source), "missing": True})
    write_artifact(target / "manifest.json", {
        "study_id": study.study_id, "reason": _SOURCE_IDENTITY_REASON,
        "claims": manifest,
    })
    # Copies and manifest exist before owned active files/links are removed.
    for claim_id in quarantined:
        _unlink_claim_if_owned(claims_dir / f"{claim_id}.json", study.study_id)
    reasons = sorted(set([*study.review_reasons, _SOURCE_IDENTITY_REASON]))
    updated = study.model_copy(update={
        "claims": [], "needs_review": True, "review_reasons": reasons,
        "version": study.version + 1,
    })
    write_node(updated, study_path)
    return updated, quarantined


def _metadata_for(path: Path, text: str) -> dict:
    if path.suffix.lower() == ".xml":
        return made_from(path.read_bytes(), jats_metadata, "jats identity")
    return text_metadata(_identity_text(path, text))


def _identity_text(path: Path, text: str) -> str:
    """The text a PDF's or a text file's identity is read from: the PDF's plain
    page text, or the stored file itself. Not the text with rebuilt tables: the
    identity header is "the first two pages", and only the plain text marks pages."""
    try:
        if path.suffix.lower() == ".pdf":
            return made_from(path.read_bytes(), pdf_bytes_to_text, "pdf text")
        return path.read_bytes().decode("utf-8", "replace")
    except (OSError, IngestError):
        return text


def _stored_text(path: Path, fallback: str) -> str:
    """The text of a full text just saved, read the way every later run reads it."""
    try:
        return _read_fulltext(path)
    except (OSError, IngestError):
        return fallback


def _final_disposition(attempts: list[dict[str, Any]]) -> str:
    dispositions = [x.get("disposition") for x in attempts]
    # Preserve the most actionable/high-risk failure.  In particular, a bad or
    # tampered local source must not be hidden merely because a later DOI route
    # was not configured or found to be closed.
    for value in ("transient_error", "identity_mismatch", "identity_ambiguous",
                  "invalid_fulltext", "invalid_source_url",
                  "access_denied", "tdm_only", "license_ambiguous", "closed_access",
                  "oa_landing_only",
                  "doi_oa_not_configured"):
        if value in dispositions:
            return value
    return "not_found"


def _pdf_candidates(discovery: dict, *, source: str, fetch, sleep,
                    attempts: list[dict[str, Any]]) -> list[dict]:
    """Discover direct PDFs from every licensed location, for either OA index.

    Both indexes use the same landing-page parser and audit shape. Failed
    landing pages do not discard a usable direct URL or another location.
    """
    for invalid in discovery.get("invalid_source_urls") or []:
        attempts.append({"source": source, "source_url": invalid["url"],
                         "disposition": "invalid_source_url", "error": invalid["error"],
                         "extraction_allowed": False})
    candidates = list(discovery.get("candidates") or [])
    if not candidates and discovery.get("pdf_url"):
        candidates = [{key: discovery.get(key) for key in (
            "pdf_url", "landing_url", "license", "host_type", "host_name",
            "version", "openalex_location_id")}]
    for landing in discovery.get("landing_candidates") or []:
        landing_url = landing.get("landing_url")
        base = {
            "source": f"{source}_landing", **landing,
            "extraction_allowed": False,
        }
        try:
            html = doi_oa._retry(fetch, landing_url, attempts=3, sleep=sleep)
        except doi_oa.DoiOaInvalidSourceUrl as exc:
            attempts.append({**base, "disposition": "invalid_source_url", "error": str(exc)})
            continue
        except doi_oa.DoiOaNotFound as exc:
            attempts.append({**base, "disposition": "not_found", "error": str(exc)})
            continue
        except doi_oa.DoiOaAccessDenied as exc:
            attempts.append({**base, "disposition": "access_denied", "error": str(exc)})
            continue
        except doi_oa.DoiOaTransientError as exc:
            attempts.append({**base, "disposition": "transient_error", "error": str(exc)})
            continue
        final_landing_url = getattr(html, "final_url", None) or landing_url
        base["final_landing_url"] = final_landing_url
        rejected: list[dict] = []
        pdf_urls = doi_oa.pdf_urls_from_landing(html, landing_url, rejected=rejected)
        for invalid in rejected:
            attempts.append({**base, "pdf_url": invalid["url"],
                             "disposition": "invalid_source_url", "error": invalid["error"]})
        attempts.append({
            **base, "disposition": ("landing_pdf_discovered" if pdf_urls
                                    else "oa_landing_only"),
            "pdf_urls": pdf_urls,
        })
        candidates.extend({
            **landing, "pdf_url": url, "source_landing_url": landing_url,
            "final_landing_url": final_landing_url,
            "discovered_via": "licensed_landing_page",
        } for url in pdf_urls)
    unique: dict[str, dict] = {}
    for candidate in candidates:
        if candidate.get("pdf_url"):
            try:
                doi_oa.validate_source_url(candidate["pdf_url"])
            except doi_oa.DoiOaInvalidSourceUrl as exc:
                attempts.append({"source": source, **candidate,
                                 "disposition": "invalid_source_url", "error": str(exc),
                                 "extraction_allowed": False})
                continue
            unique.setdefault(candidate["pdf_url"], candidate)
    return list(unique.values())


def _resolution_record(study, resolution: FulltextResolution, *,
                       quarantined_claim_ids: list[str] | None = None,
                       run_id: str = "adhoc") -> dict:
    """Keep the headline disposition and all independent source outcomes."""
    source_dispositions: dict[str, set[str]] = {}
    for attempt in resolution.attempts:
        if attempt.get("disposition"):
            source_dispositions.setdefault(attempt.get("source") or "unknown", set()).add(
                attempt["disposition"])
    observed = {resolution.disposition}
    for values in source_dispositions.values():
        observed.update(values)
    return {
        "study_id": study.study_id, "pmid": study.identifiers.get("pmid"),
        "doi": study.identifiers.get("doi"), "title": study.title,
        "disposition": resolution.disposition, "source": resolution.source,
        "checked_at": datetime.now(timezone.utc).isoformat(), "checked_run_id": run_id,
        "source_text_sha256": (hashlib.sha256(resolution.text.encode("utf-8")).hexdigest()
                               if resolution.text is not None else None),
        "source_path": str(resolution.source_path) if resolution.source_path else None,
        "extraction_allowed": resolution.text is not None,
        "newly_acquired": resolution.newly_acquired,
        "requires_reextract": resolution.requires_reextract,
        "quarantined_claim_ids": quarantined_claim_ids or [],
        "observed_dispositions": sorted(observed),
        "source_dispositions": {key: sorted(values)
                                for key, values in source_dispositions.items()},
        "attempts": resolution.attempts,
    }


def _recovery_disposition_counts(records: list[dict]) -> dict[str, int]:
    """Count each unresolved study once per observed disposition, not per retry."""
    return dict(Counter(
        value for record in records if not record["extraction_allowed"]
        for value in record["observed_dispositions"]))


def resolve_fulltext(study, fulltext_dir: Path, fetch, api_key, sleep=None, *,
                     run_dir: Path | None = None, run_id: str = "adhoc",
                     oa_fetch=None, openalex_fetch=None, pmc_cloud_fetch=None,
                     unpaywall_email: str | None = None, look_online: bool = True
                     ) -> FulltextResolution:
    """Resolve local -> PMC -> PMC Cloud -> Unpaywall -> OpenAlex.

    With `look_online` False only the files already in the store are read.

    Downloaded bytes first land in the current run's candidate directory.  Only
    an exact, conflict-free identity match is promoted to immutable versioned
    storage and made active in ``fulltext/index.json``.
    """
    attempts: list[dict[str, Any]] = []
    sleeper = sleep or time.sleep
    if index_error := _fulltext_index_error(fulltext_dir):
        attempts.append({
            "source": "local_index", "disposition": "transient_error",
            "error": index_error, "extraction_allowed": False,
        })
        return FulltextResolution(
            None, None, disposition="transient_error", attempts=attempts)
    indexed, indexed_path_error, has_indexed_entry = _indexed_location(
        fulltext_dir, study.study_id)
    indexed_entry = _indexed_entry(fulltext_dir, study.study_id)
    if has_indexed_entry and indexed_path_error:
        attempts.append({
            "source": "local", "path": indexed_entry.get("active_path"),
            "disposition": "invalid_fulltext",
            "error": indexed_path_error, "extraction_allowed": False,
            "automated": True,
        })

    for path in _candidate_paths(fulltext_dir, study.study_id):
        automated = path.suffix.lower() in {".xml", ".pdf"} or path == indexed
        if path == indexed and (hash_error := _index_hash_check(
                fulltext_dir, study.study_id, path)):
            attempts.append({"source": "local", "path": str(path),
                             "disposition": "invalid_fulltext",
                             "extraction_allowed": False, "automated": True,
                             **hash_error})
            continue
        try:
            text = _read_fulltext(path)
            metadata = _metadata_for(path, text)
        except (OSError, IngestError) as exc:
            attempts.append({"source": "local", "path": str(path),
                             "disposition": "invalid_fulltext", "error": str(exc),
                             "extraction_allowed": False,
                             "automated": automated})
            continue
        # Legacy XML may have been populated by the old automatic PMC resolver,
        # so it must satisfy the strict automated gate. Text/Markdown files are
        # deliberate manual placements and count as user attestation.
        pending = bool(path == indexed and indexed_entry.get("extraction_pending"))
        decision = check_identity(study, metadata, automated=automated,
                                  confirmed=path == indexed and _confirmed(fulltext_dir, study.study_id))
        if not text.strip():
            decision = {**decision, "disposition": "invalid_fulltext",
                        "extraction_allowed": False, "error": "empty rendered text"}
        indexed_provenance = None
        if path == indexed:
            indexed_provenance = {
                key: indexed_entry.get(key) for key in (
                    "source", "source_url", "license", "pmcid", "doi",
                    "source_path", "source_filename", "source_sha256",
                    "identity_match",
                    "acquired_run_id", "sha256")
                if indexed_entry.get(key) is not None
            }
        record = {"source": "local", "path": str(path),
                  "extraction_pending": pending,
                  "indexed_provenance": indexed_provenance, **decision}
        attempts.append(record)
        if decision["extraction_allowed"] and text.strip():
            return FulltextResolution(text, "local", source_path=path,
                                      disposition=decision["disposition"],
                                      attempts=attempts,
                                      requires_reextract=pending)

    if not look_online:
        return FulltextResolution(
            None, None, attempts=attempts,
            disposition=attempts[-1]["disposition"] if attempts else "not_checked")

    pmid = study.identifiers.get("pmid")
    pmcid = None
    if pmid and fetch is not None:
        pmc_audit: dict = {}
        try:
            xml, pmcid = pmc.fetch_pmc_xml(
                pmid, fetch=fetch, api_key=api_key, sleep=sleeper,
                audit=pmc_audit)
        except pmc.PmcTransientError as exc:
            attempts.append({"source": "pmc", "disposition": "transient_error",
                             "error": str(exc), "extraction_allowed": False,
                             **pmc_audit})
            xml, pmcid = None, None
        if xml:
            candidate = None
            if run_dir is not None:
                candidate = run_dir / "fulltext-candidates" / f"{study.study_id}-pmc.xml"
                candidate.parent.mkdir(parents=True, exist_ok=True)
                candidate.write_bytes(xml)
            decision = check_identity(study, jats_metadata(xml), automated=True,
                                      candidate_pmcid=pmcid)
            text = pmc.jats_to_text(xml)
            if not text.strip():
                decision = {**decision, "disposition": "invalid_fulltext",
                            "extraction_allowed": False, "error": "empty rendered text"}
            record = {"source": "pmc", "candidate_path": str(candidate) if candidate else None,
                      "source_url": f"https://pmc.ncbi.nlm.nih.gov/articles/PMC{pmcid}/",
                      **pmc_audit, **decision}
            attempts.append(record)
            if decision["extraction_allowed"] and text:
                try:
                    path = _promote_version(
                        fulltext_dir, study.study_id, run_id, ".xml", xml, {
                            "source": "pmc", "pmcid": pmcid,
                            "source_url": (
                                f"https://pmc.ncbi.nlm.nih.gov/articles/PMC{pmcid}/"),
                            "identity": decision, "acquired_run_id": run_id,
                        })
                except OSError as exc:
                    attempts.append({
                        "source": "pmc", "disposition": "transient_error",
                        "error": f"fulltext_persist_failed: {exc}",
                        "extraction_allowed": False,
                    })
                else:
                    return FulltextResolution(
                        text, "pmc", pmcid=pmcid, source_path=path,
                        disposition="pmc_verified", attempts=attempts,
                        newly_acquired=True, requires_reextract=True)
        elif not any(x.get("source") == "pmc" for x in attempts):
            attempts.append({"source": "pmc", "disposition": "not_found",
                             "extraction_allowed": False, **pmc_audit})

    # The current PMC Article Dataset publishes versioned PDF and plain-text
    # files in a public S3 bucket. This route can recover an article whose
    # EFetch JATS record exists but renders without a usable body.
    if pmcid and pmc_cloud_fetch is not None:
        doi = study.identifiers.get("doi")
        try:
            discovery = pmc_cloud.discover(
                pmcid, pmid=pmid, doi=doi, fetch=pmc_cloud_fetch,
                sleep=sleeper)
        except doi_oa.DoiOaTransientError as exc:
            attempts.append({
                "source": "pmc_cloud", "disposition": "transient_error",
                "error": str(exc), "extraction_allowed": False,
            })
        except doi_oa.DoiOaAccessDenied as exc:
            attempts.append({
                "source": "pmc_cloud", "disposition": "access_denied",
                "error": str(exc), "extraction_allowed": False,
            })
        except doi_oa.DoiOaInvalidSourceUrl as exc:
            attempts.append({
                "source": "pmc_cloud", "disposition": "invalid_source_url",
                "error": str(exc), "extraction_allowed": False,
            })
        else:
            base = {"source": "pmc_cloud", **discovery,
                    "extraction_allowed": False}
            if discovery.get("disposition") != "pmc_cloud_candidate":
                attempts.append(base)
            else:
                candidates = discovery.get("candidates") or []
                for candidate_number, location in enumerate(candidates, start=1):
                    candidate_base = {
                        **base,
                        **{key: location.get(key) for key in (
                            "version_id", "metadata_url", "source_url",
                            "file_type", "license", "title")},
                        "candidate_number": candidate_number,
                        "candidate_count": len(candidates),
                    }
                    try:
                        raw = doi_oa._retry(
                            pmc_cloud_fetch, location["source_url"], attempts=3,
                            sleep=sleeper)
                    except doi_oa.DoiOaInvalidSourceUrl as exc:
                        attempts.append({**candidate_base, "disposition": "invalid_source_url",
                                         "error": str(exc)})
                        continue
                    except doi_oa.DoiOaNotFound as exc:
                        attempts.append({
                            **candidate_base, "disposition": "not_found",
                            "error": str(exc),
                        })
                        continue
                    except doi_oa.DoiOaAccessDenied as exc:
                        attempts.append({
                            **candidate_base, "disposition": "access_denied",
                            "error": str(exc),
                        })
                        continue
                    except doi_oa.DoiOaTransientError as exc:
                        attempts.append({
                            **candidate_base, "disposition": "transient_error",
                            "error": str(exc),
                        })
                        continue
                    file_type = location.get("file_type")
                    suffix = ".pdf" if file_type == "pdf" else ".txt"
                    candidate = None
                    if run_dir is not None:
                        candidate = (
                            run_dir / "fulltext-candidates" /
                            f"{study.study_id}-pmc-cloud-{candidate_number}{suffix}")
                        candidate.parent.mkdir(parents=True, exist_ok=True)
                        candidate.write_bytes(raw)
                    candidate_path = str(candidate) if candidate else None
                    try:
                        if file_type == "pdf":
                            if not raw.lstrip().startswith(b"%PDF"):
                                raise IngestError("PMC Cloud candidate is not a PDF")
                            text = pdf_bytes_to_text(raw)
                        else:
                            text = raw.decode("utf-8", "replace")
                    except (IngestError, UnicodeError) as exc:
                        attempts.append({
                            **candidate_base, "candidate_path": candidate_path,
                            "disposition": "invalid_fulltext", "error": str(exc),
                        })
                        continue
                    decision = check_identity(
                        study, text_metadata(text, title=location.get("title")),
                        automated=True, candidate_pmcid=pmcid)
                    if not text.strip():
                        decision = {
                            **decision, "disposition": "invalid_fulltext",
                            "extraction_allowed": False,
                            "error": "empty rendered text",
                        }
                    record = {
                        **candidate_base, "candidate_path": candidate_path,
                        **decision,
                    }
                    attempts.append(record)
                    if not (decision["extraction_allowed"] and text.strip()):
                        continue
                    try:
                        path = _promote_version(
                            fulltext_dir, study.study_id, run_id, suffix, raw, {
                                "source": "pmc_cloud", "pmcid": pmcid,
                                "pmid": location.get("pmid"),
                                "doi": location.get("doi"),
                                "source_url": location.get("source_url"),
                                "license": location.get("license"),
                                "pmc_version_id": location.get("version_id"),
                                "metadata_url": location.get("metadata_url"),
                                "identity": decision,
                                "acquired_run_id": run_id,
                            })
                    except OSError as exc:
                        attempts.append({
                            "source": "pmc_cloud",
                            "disposition": "transient_error",
                            "error": f"fulltext_persist_failed: {exc}",
                            "extraction_allowed": False,
                        })
                    else:
                        return FulltextResolution(
                            _stored_text(path, text), "pmc_cloud", pmcid=pmcid, source_path=path,
                            disposition="pmc_cloud_verified", attempts=attempts,
                            newly_acquired=True, requires_reextract=True)

    doi = study.identifiers.get("doi")
    if doi:
        try:
            discovery = doi_oa.discover(
                doi, unpaywall_email or "", fetch=oa_fetch or doi_oa._default_fetch,
                sleep=sleeper)
        except doi_oa.DoiOaTransientError as exc:
            attempts.append({"source": "doi_oa", "disposition": "transient_error",
                             "error": str(exc), "extraction_allowed": False})
        except doi_oa.DoiOaInvalidSourceUrl as exc:
            attempts.append({"source": "doi_oa", "disposition": "invalid_source_url",
                             "error": str(exc), "extraction_allowed": False})
        else:
            base = {"source": "doi_oa", **discovery, "extraction_allowed": False}
            candidates = _pdf_candidates(
                discovery, source="doi_oa", fetch=oa_fetch or doi_oa._default_fetch,
                sleep=sleeper, attempts=attempts)
            if not candidates:
                attempts.append(base)
            else:
                for candidate_number, location in enumerate(candidates, start=1):
                    candidate_base = {
                        **base,
                        **{key: location.get(key) for key in (
                            "pdf_url", "landing_url", "source_landing_url",
                            "final_landing_url", "discovered_via", "license", "host_type", "version")},
                        "candidate_number": candidate_number,
                        "candidate_count": len(candidates),
                    }
                    try:
                        raw = doi_oa.download_pdf(
                            location["pdf_url"],
                            fetch=oa_fetch or doi_oa._default_fetch,
                            sleep=sleeper)
                    except doi_oa.DoiOaInvalidSourceUrl as exc:
                        attempts.append({**candidate_base, "disposition": "invalid_source_url",
                                         "error": str(exc)})
                        continue
                    except doi_oa.DoiOaNotFound as exc:
                        attempts.append({**candidate_base, "disposition": "not_found",
                                         "error": str(exc)})
                        continue
                    except doi_oa.DoiOaAccessDenied as exc:
                        attempts.append({**candidate_base, "disposition": "access_denied",
                                         "error": str(exc)})
                        continue
                    except doi_oa.DoiOaTransientError as exc:
                        attempts.append({**candidate_base, "disposition": "transient_error",
                                         "error": str(exc)})
                        continue
                    candidate = None
                    if run_dir is not None:
                        candidate = (run_dir / "fulltext-candidates" /
                                     f"{study.study_id}-doi-{candidate_number}.pdf")
                        candidate.parent.mkdir(parents=True, exist_ok=True)
                        candidate.write_bytes(raw)
                    candidate_path = str(candidate) if candidate else None
                    if not raw.lstrip().startswith(b"%PDF"):
                        attempts.append({**candidate_base,
                                         "candidate_path": candidate_path,
                                         "disposition": "invalid_fulltext",
                                         "error": "OA candidate is not a PDF"})
                        continue
                    try:
                        text = pdf_bytes_to_text(raw)
                    except IngestError as exc:
                        attempts.append({**candidate_base,
                                         "candidate_path": candidate_path,
                                         "disposition": "invalid_fulltext",
                                         "error": str(exc)})
                        continue
                    decision = check_identity(
                        study, text_metadata(text, title=discovery.get("title")),
                        automated=True)
                    if not text.strip():
                        decision = {
                            **decision, "disposition": "invalid_fulltext",
                            "extraction_allowed": False,
                            "error": "empty rendered text",
                        }
                    record = {**candidate_base, "candidate_path": candidate_path,
                              **decision}
                    attempts.append(record)
                    if not (decision["extraction_allowed"] and text.strip()):
                        continue
                    try:
                        path = _promote_version(
                            fulltext_dir, study.study_id, run_id,
                            ".pdf", raw, {
                                "source": "doi_oa",
                                "doi": discovery.get("doi"),
                                "source_url": location.get("pdf_url"),
                                "source_landing_url": location.get(
                                    "source_landing_url"),
                                "final_landing_url": location.get("final_landing_url"),
                                "discovered_via": location.get("discovered_via"),
                                "license": location.get("license"),
                                "identity": decision,
                                "acquired_run_id": run_id,
                            })
                    except OSError as exc:
                        attempts.append({
                            "source": "doi_oa",
                            "disposition": "transient_error",
                            "error": f"fulltext_persist_failed: {exc}",
                            "extraction_allowed": False,
                        })
                    else:
                        return FulltextResolution(
                            _stored_text(path, text), "doi_oa", source_path=path,
                            disposition="doi_oa_verified",
                            attempts=attempts, newly_acquired=True,
                            requires_reextract=True)

        # OpenAlex indexes publisher and repository copies independently and
        # can expose an explicitly licensed location absent from Unpaywall.
        # The same strict DOI, embedded-document identity, and license gates
        # apply before any candidate becomes an active source.
        # The tools layer only enables OpenAlex with an injected transport.
        # CLI/UI supply the real client; offline callers never acquire an
        # implicit network dependency. Unpaywall contact configuration is unrelated.
        openalex_transport = openalex_fetch
        try:
            if openalex_transport is None or openalex_transport is False:
                raise doi_oa.DoiOaNotFound("OpenAlex transport not configured")
            discovery = openalex_oa.discover(
                doi, unpaywall_email or "",
                fetch=openalex_transport or doi_oa._default_fetch,
                sleep=sleeper)
        except doi_oa.DoiOaNotFound:
            discovery = None
        except doi_oa.DoiOaAccessDenied as exc:
            discovery = None
            attempts.append({"source": "openalex_oa", "disposition": "access_denied",
                             "error": str(exc), "extraction_allowed": False})
        except doi_oa.DoiOaTransientError as exc:
            attempts.append({"source": "openalex_oa", "disposition": "transient_error",
                             "error": str(exc), "extraction_allowed": False})
        except doi_oa.DoiOaInvalidSourceUrl as exc:
            attempts.append({"source": "openalex_oa", "disposition": "invalid_source_url",
                             "error": str(exc), "extraction_allowed": False})
        else:
            if discovery is None:
                return FulltextResolution(
                    None, None, disposition=_final_disposition(attempts),
                    attempts=attempts)
            base = {"source": "openalex_oa", **discovery,
                    "extraction_allowed": False}
            candidates = _pdf_candidates(
                discovery, source="openalex_oa", fetch=openalex_transport,
                sleep=sleeper, attempts=attempts)
            if not candidates:
                attempts.append(base)
            else:
                for candidate_number, location in enumerate(candidates, start=1):
                    candidate_base = {
                        **base,
                        **{key: location.get(key) for key in (
                            "pdf_url", "landing_url", "license", "host_type",
                            "host_name", "version", "openalex_location_id",
                            "source_landing_url", "final_landing_url", "discovered_via")},
                        "candidate_number": candidate_number,
                        "candidate_count": len(candidates),
                    }
                    try:
                        raw = doi_oa.download_pdf(
                            location["pdf_url"],
                            fetch=openalex_transport or doi_oa._default_fetch,
                            sleep=sleeper)
                    except doi_oa.DoiOaInvalidSourceUrl as exc:
                        attempts.append({**candidate_base, "disposition": "invalid_source_url",
                                         "error": str(exc)})
                        continue
                    except doi_oa.DoiOaNotFound as exc:
                        attempts.append({**candidate_base, "disposition": "not_found",
                                         "error": str(exc)})
                        continue
                    except doi_oa.DoiOaAccessDenied as exc:
                        attempts.append({**candidate_base, "disposition": "access_denied",
                                         "error": str(exc)})
                        continue
                    except doi_oa.DoiOaTransientError as exc:
                        attempts.append({**candidate_base, "disposition": "transient_error",
                                         "error": str(exc)})
                        continue
                    candidate = None
                    if run_dir is not None:
                        candidate = (run_dir / "fulltext-candidates" /
                                     f"{study.study_id}-openalex-{candidate_number}.pdf")
                        candidate.parent.mkdir(parents=True, exist_ok=True)
                        candidate.write_bytes(raw)
                    candidate_path = str(candidate) if candidate else None
                    if not raw.lstrip().startswith(b"%PDF"):
                        attempts.append({**candidate_base,
                                         "candidate_path": candidate_path,
                                         "disposition": "invalid_fulltext",
                                         "error": "OpenAlex candidate is not a PDF"})
                        continue
                    try:
                        text = pdf_bytes_to_text(raw)
                    except IngestError as exc:
                        attempts.append({**candidate_base,
                                         "candidate_path": candidate_path,
                                         "disposition": "invalid_fulltext",
                                         "error": str(exc)})
                        continue
                    decision = check_identity(
                        study, text_metadata(text, title=discovery.get("title")),
                        automated=True)
                    if not text.strip():
                        decision = {
                            **decision, "disposition": "invalid_fulltext",
                            "extraction_allowed": False,
                            "error": "empty rendered text",
                        }
                    record = {**candidate_base, "candidate_path": candidate_path,
                              **decision}
                    attempts.append(record)
                    if not (decision["extraction_allowed"] and text.strip()):
                        continue
                    try:
                        path = _promote_version(
                            fulltext_dir, study.study_id, run_id, ".pdf", raw, {
                                "source": "openalex_oa",
                                "doi": discovery.get("doi"),
                                "source_url": location.get("pdf_url"),
                                "source_landing_url": location.get("source_landing_url"),
                                "final_landing_url": location.get("final_landing_url"),
                                "discovered_via": location.get("discovered_via"),
                                "license": location.get("license"),
                                "openalex_id": discovery.get("openalex_id"),
                                "openalex_location_id": location.get(
                                    "openalex_location_id"),
                                "identity": decision,
                                "acquired_run_id": run_id,
                            })
                    except OSError as exc:
                        attempts.append({
                            "source": "openalex_oa",
                            "disposition": "transient_error",
                            "error": f"fulltext_persist_failed: {exc}",
                            "extraction_allowed": False,
                        })
                    else:
                        return FulltextResolution(
                            _stored_text(path, text), "openalex_oa", source_path=path,
                            disposition="openalex_oa_verified",
                            attempts=attempts, newly_acquired=True,
                            requires_reextract=True)

    return FulltextResolution(None, None, disposition=_final_disposition(attempts),
                              attempts=attempts)


def _noted_disagreement(claim, reported):
    """The claim's finding with the paper's two printed numbers added, when the
    verifier reported them, they involve this claim's own estimate, and the
    extractor had not already noted them. None otherwise. A verifier reads a
    window of the paper and may report a disagreement about a neighbouring
    result; that one is dropped. Only the note is added: the claim's own number
    and its ids stay as they are."""
    finding = claim.finding
    if finding is None or finding.value is None or finding.source_disagreement is not None:
        return None
    mark = source_disagreement(reported, noted_by="verifier")
    if mark is None or not any(
            printed_value_has(side, finding.value)
            for side in (mark.text_value, mark.other_value) if side):
        return None
    return finding.model_copy(update={"source_disagreement": mark})


PRINTED_INTERVAL_RULE = "printed-interval-v1"


def _hold_unprinted_interval(claim, source_text, verdict: dict) -> dict:
    """A verified claim whose confidence interval the paper does not print is not
    passed: it becomes unsupported (numbers not found in the source). Any other
    verdict, and a claim without an interval, is returned as it is.

    The verifiers read the claim beside a passage and accept a number that fits
    the sentence. Whether the interval is printed anywhere in the text the
    extractor read is a plain search, so it is done here, after them, for every
    verifier. Their reason is kept in the note."""
    if verdict.get("status") != "verified":
        return verdict
    if interval_printed(getattr(claim, "finding", None), source_text) is not False:
        return verdict
    low, high = claim.finding.ci
    meta = dict(verdict.get("_meta") or {})
    meta["call_trace"] = [*(meta.get("call_trace") or []), {
        "attempt": 0, "role": "printed_interval", "outcome": "unsupported",
        "error": None, "raw_response": None, "latency_ms": 0,
        "rule": PRINTED_INTERVAL_RULE,
    }]
    said = (verdict.get("reason") or "").strip()
    reason = (f"the claim's confidence interval ({low:g} to {high:g}) is not printed in "
              "the paper text or figure readings, so the claim is not passed"
              + (f"; the verifiers had accepted it: {said}" if said else ""))
    return {**verdict, "status": "unsupported", "cause": "source_not_found",
            "reason": reason, "source_value": None, "_meta": meta}


def _verify_claim(claim, source_text, verifier, input_reference: dict | None = None):
    """Run the verifier over a built claim; stamp extraction_check and flag a
    mismatch/unsupported verdict for review. Fail-OPEN: verifier down keeps the
    claim but records a technical failure and routes it to review. Returns
    (claim, was_mismatched, had_technical_failure)."""
    try:
        v = verifier.verify(claim, source_text)
    except VerifierUnreachable as exc:
        note = f"verifier technical failure: {exc}"
        check = Verification(
            status="technical_failure", note=note,
            checked_at=datetime.now(timezone.utc).isoformat(),
            backend=exc.backend, model=exc.model, attempts=exc.attempts,
            failure_type=exc.failure_type, cause="technical_failure",
            prompt_version=next((x.get("prompt_version") for x in exc.call_trace
                                 if x.get("prompt_version")), None),
            input_reference=input_reference, call_trace=exc.call_trace,
        )
        reasons = list(claim.review_reasons) + [f"verify: technical_failure — {note}"]
        return claim.model_copy(update={
            "extraction_check": check,
            "needs_review": True,
            "review_reasons": sorted(set(reasons)),
        }), False, True
    v = _hold_unprinted_interval(claim, source_text, v)
    status = v.get("status")
    sv = v.get("source_value")
    note = (v.get("reason") or "") + (f" | source: {sv}" if sv else "")
    meta = v.get("_meta") or {}
    if status not in ("verified", "mismatch", "unsupported"):
        invalid_note = f"verifier returned invalid status: {status!r}"
        check = Verification(
            status="technical_failure", note=invalid_note,
            checked_at=datetime.now(timezone.utc).isoformat(),
            backend=meta.get("backend"), model=meta.get("model"),
            attempts=meta.get("attempts"), failure_type="invalid_verdict",
            cause="technical_failure",
            prompt_version=next((x.get("prompt_version") for x in meta.get("call_trace") or []
                                 if x.get("prompt_version")), None),
            input_reference=input_reference,
            call_trace=meta.get("call_trace") or [],
        )
        reasons = [*claim.review_reasons,
                   f"verify: technical_failure — {invalid_note}"]
        return claim.model_copy(update={
            "extraction_check": check, "needs_review": True,
            "review_reasons": sorted(set(reasons)),
        }), False, True
    cause = v.get("cause") or default_verification_cause(
        status, claim.content_assessment.evidence_type)
    degraded_verdict = bool(meta.get("failure_type"))
    invalid_cause = not verification_cause_valid(status, cause) or degraded_verdict
    if invalid_cause:
        cause = "unclassified"
    upd = {"extraction_check": Verification(
        status=status, note=note.strip(" |"),
        checked_at=datetime.now(timezone.utc).isoformat(),
        backend=meta.get("backend"), model=meta.get("model"),
        attempts=meta.get("attempts"), failure_type=meta.get("failure_type"),
        cause=cause,
        prompt_version=next((x.get("prompt_version") for x in meta.get("call_trace") or []
                             if x.get("prompt_version")), None),
        input_reference=input_reference,
        call_trace=meta.get("call_trace") or [],
    )}
    noted = _noted_disagreement(claim, v.get("disagreement"))
    if noted is not None:
        upd["finding"] = noted
    mismatched = status in ("mismatch", "unsupported")
    if mismatched or invalid_cause:
        reasons = list(claim.review_reasons) + [
            f"verify: {status}/{cause} — {note}".strip()]
        upd["needs_review"] = True
        upd["review_reasons"] = sorted(set(reasons))
    return claim.model_copy(update=upd), mismatched, degraded_verdict


def _link_claims_to_study(study_path: Path, claim_ids: list[str]) -> None:
    """Update the study node's `claims` list in place (preserving all other fields)."""
    data = json.loads(study_path.read_text(encoding="utf-8"))
    data["claims"] = claim_ids
    study_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                          encoding="utf-8")


def _restore_file(path: Path, content: bytes | None) -> None:
    """Best-effort atomic restore used by the study-level Claim-set commit."""
    if content is None:
        path.unlink(missing_ok=True)
        return
    tmp = path.with_name(f".{path.name}.rollback.tmp")
    tmp.write_bytes(content)
    tmp.replace(path)


def _added_by_hand(path: Path) -> bool:
    try:
        return read_node(path).added_by_hand is not None
    except (OSError, ValueError, AttributeError):
        return False


def _commit_claim_set(study, study_path: Path, claims_dir: Path,
                      old_claim_ids: set[str], completed_claims: list):
    """Replace one Study's Claim set as one rollback-protected commit.

    All model work has already crossed the completion gate.  Each node write is
    atomic and, if any write/prune fails, every touched Claim plus the Study node
    is restored to its pre-commit bytes before the exception is re-raised.

    A finding a person added by hand is not the extraction's to replace: it stays.
    """
    new_ids = [claim.claim_id for claim in completed_claims]
    by_hand = sorted(claim_id for claim_id in old_claim_ids - set(new_ids)
                     if _added_by_hand(claims_dir / f"{claim_id}.json"))
    old_claim_ids = old_claim_ids - set(by_hand)
    claim_paths = {
        claim_id: claims_dir / f"{claim_id}.json"
        for claim_id in old_claim_ids | set(new_ids)
    }
    snapshots = {
        path: path.read_bytes() if path.exists() else None
        for path in claim_paths.values()
    }
    study_snapshot = study_path.read_bytes()
    committed_study = study.model_copy(update={"claims": [*new_ids, *by_hand]})
    try:
        for claim in completed_claims:
            write_node(claim, claim_paths[claim.claim_id])
        for stale_id in old_claim_ids - set(new_ids):
            _unlink_claim_if_owned(claim_paths[stale_id], study.study_id)
        write_node(committed_study, study_path)
    except BaseException:
        for path, content in snapshots.items():
            _restore_file(path, content)
        _restore_file(study_path, study_snapshot)
        raise
    return committed_study


def _store_integrity(store: Path) -> dict:
    """Check identifiers, filenames, and study↔claim links after persistence."""
    errors: list[dict] = []
    seen: set[str] = set()
    claims_dir = store / "claims"
    studies_dir = store / "studies"
    for path in sorted(claims_dir.glob("c_*.json")):
        try:
            claim = read_node(path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            errors.append({"path": str(path), "error": f"unreadable:{type(exc).__name__}"})
            continue
        if claim.claim_id in seen:
            errors.append({"claim_id": claim.claim_id, "error": "duplicate_claim_id"})
        seen.add(claim.claim_id)
        if path.stem != claim.claim_id:
            errors.append({"claim_id": claim.claim_id, "path": str(path),
                           "error": "filename_id_mismatch"})
        study_path = studies_dir / f"{claim.study_id}.json"
        if not study_path.exists():
            errors.append({"claim_id": claim.claim_id, "error": "missing_study"})
        else:
            owner = read_node(study_path)
            if claim.claim_id not in owner.claims:
                errors.append({"claim_id": claim.claim_id, "study_id": claim.study_id,
                               "error": "claim_not_linked_from_study"})
    for path in sorted(studies_dir.glob("s_*.json")):
        study = read_node(path)
        link_counts = Counter(study.claims)
        for claim_id, occurrences in sorted(link_counts.items()):
            if occurrences > 1:
                errors.append({
                    "study_id": study.study_id,
                    "claim_id": claim_id,
                    "occurrences": occurrences,
                    "error": "duplicate_claim_link",
                })
        for claim_id in study.claims:
            claim_path = claims_dir / f"{claim_id}.json"
            if not claim_path.exists():
                errors.append({"study_id": study.study_id, "claim_id": claim_id,
                               "error": "missing_linked_claim"})
                continue
            linked = read_node(claim_path)
            if linked.study_id != study.study_id:
                errors.append({"study_id": study.study_id, "claim_id": claim_id,
                               "error": "claim_links_other_study"})
    return {"status": "pass" if not errors else "fail",
            "claims_scanned": len(seen), "errors": errors}


def _sync_claim_hierarchy(store: Path) -> dict[str, int]:
    """Rebuild derived Family/Estimand indexes from authoritative Claims, writing only
    the files whose content changes."""
    claims = [shared_node(path) for path in sorted((store / "claims").glob("c_*.json"))]
    families, estimands = build_hierarchy_nodes(claims)
    targets = (("claim_families", families, "claim_family_id"),
               ("estimands", estimands, "estimand_id"))
    for dirname, nodes, id_field in targets:
        directory = store / dirname
        directory.mkdir(parents=True, exist_ok=True)
        wanted = set()
        for node in nodes:
            node_id = getattr(node, id_field)
            wanted.add(node_id)
            path = directory / f"{node_id}.json"
            try:
                same = content_digest(path) == hashlib.sha256(node_text(node).encode("utf-8")).digest()
            except OSError:
                same = False
            if not same:
                write_node(node, path)
        for stale in directory.glob("*.json"):
            if stale.stem not in wanted:
                stale.unlink()
    return {"claim_families": len(families), "estimands": len(estimands)}


def run_acquire_fulltext(store_dir: str | Path, fetch=None,
                         api_key: str | None = None, sleep=None, *,
                         oa_fetch=None, openalex_fetch=None, pmc_cloud_fetch=None,
                         unpaywall_email: str | None = None,
                         study_ids: list[str] | None = None,
                         on_progress: Callable = _noop) -> dict:
    """Acquire and audit accepted studies' sources without any model calls.

    Existing immutable sources are reused. New sources remain extraction_pending;
    this operation never modifies Claims or marks extraction as complete. Callers
    inject the configured OpenAlex/PMC Cloud transports explicitly, independently
    of whether an Unpaywall contact email is configured.
    """
    store = Path(store_dir)
    all_paths = sorted((store / "studies").glob("s_*.json"))
    requested = set(study_ids) if study_ids is not None else None
    if requested is not None:
        missing = requested - {path.stem for path in all_paths}
        if missing:
            raise ValueError(f"unknown study IDs: {', '.join(sorted(missing))}")
    paths = [path for path in all_paths if requested is None or path.stem in requested]
    fulltext_dir = store / "fulltext"
    fulltext_dir.mkdir(parents=True, exist_ok=True)
    run_id, run_dir = start_run(store, "acquire-fulltext")
    records: list[dict] = []
    needs_fulltext, errors = [], []
    verified = acquired = pending = 0
    on_progress({"phase": "acquire_fulltext", "i": 0, "n": len(paths)})
    for ordinal, path in enumerate(paths, 1):
        study = read_node(path)
        on_progress({"phase": "acquire_fulltext", "i": ordinal,
                     "n": len(paths), "item": study.study_id})
        resolution = resolve_fulltext(
            study, fulltext_dir, fetch, api_key, sleep=sleep,
            run_dir=run_dir, run_id=run_id, oa_fetch=oa_fetch,
            openalex_fetch=openalex_fetch, pmc_cloud_fetch=pmc_cloud_fetch,
            unpaywall_email=unpaywall_email)
        record = _resolution_record(study, resolution, run_id=run_id)
        records.append(record)
        write_artifact(run_dir / "fulltext-resolution" / f"{study.study_id}.json", record)
        update_fulltext_status(fulltext_dir, [record])
        if resolution.text is not None:
            verified += 1
            acquired += int(resolution.newly_acquired)
            pending += int(resolution.requires_reextract or
                           extraction_decision(study, has_fulltext=True)[0])
        else:
            entry = {key: record[key] for key in (
                "study_id", "pmid", "doi", "title", "disposition",
                "observed_dispositions", "source_dispositions")}
            (errors if resolution.disposition == "transient_error"
             else needs_fulltext).append(entry)
    result = {
        "scope": "selected" if requested is not None else "all",
        "selected_study_ids": sorted(requested) if requested is not None else None,
        "studies_in_store": len(all_paths),
        "studies_total": len(paths), "fulltext_verified": verified,
        "newly_acquired": acquired, "pending_extraction": pending,
        "needs_fulltext": needs_fulltext, "fulltext_errors": errors,
        "fulltext_disposition_counts": dict(Counter(r["disposition"] for r in records)),
        "fulltext_recovery_disposition_counts": _recovery_disposition_counts(records),
        "fulltext_resolutions": records, "run_id": run_id,
    }
    write_artifact(run_dir / "result.json", result)
    receipt_path = fulltext_dir / "acquisition.json"
    receipt_tmp = fulltext_dir / f".acquisition-{uuid4().hex}.tmp"
    try:
        write_artifact(receipt_tmp, result)
        receipt_tmp.replace(receipt_path)
    finally:
        receipt_tmp.unlink(missing_ok=True)
    return result


class ProtocolContext(NamedTuple):
    """What the project's protocol implies for an extraction."""
    scope: str | None        # scope to extract against
    namespace: str | None    # chunk-cache namespace, set once the protocol has changed
    version: int | None      # the project's current protocol version, if it has one
    pending: bool            # the protocol changed since the last completed extraction


def protocol_context(store: Path, scope: str | None) -> ProtocolContext:
    """Read the project's protocol for an extraction. Shared by the real run and
    the dry run.

    A new research plan must not reuse claims or chunk drafts made under the
    old scope, so after a protocol change every study is extracted again. That
    is tracked per study (`protocol_forces`), not per run: a run cut short by a
    cost cap must not make the studies it finished be paid for again.
    """
    from living_evidence.tools.state.io import load_state, state_path
    namespace = None
    version = None
    pending = False
    if state_path(store).exists():
        state = load_state(store)
        if state.protocol is not None:
            version = state.protocol.version
            if scope is None:
                scope = state.protocol.scope_string
        if state.protocol_changed_at and state.protocol:
            namespace = f"protocol-v{state.protocol.version}"
            extraction = state.phases.get("extract")
            pending = (not extraction or not extraction.last_run or
                       extraction.last_run < state.protocol_changed_at)
    return ProtocolContext(scope, namespace, version, pending)


def protocol_forces(context: ProtocolContext, previous_coverage: dict | None) -> bool:
    """True when this study has not yet been extracted under the current protocol."""
    return bool(context.pending and
                (previous_coverage or {}).get("protocol_version") != context.version)


def fulltext_extraction_pending(fulltext_dir: Path, study_id: str) -> bool:
    """True when full text acquired for this study is still waiting to be extracted
    (set by full-text acquisition, cleared when the study is extracted)."""
    if _fulltext_index_error(fulltext_dir):
        return False
    return (bool(_indexed_entry(fulltext_dir, study_id).get("extraction_pending")) and
            _indexed_path(fulltext_dir, study_id) is not None)


def selected_studies(store: Path, study_ids: list[str] | None = None) -> list[Path]:
    """The project's study files, or only those of `study_ids`."""
    paths = sorted((Path(store) / "studies").glob("s_*.json"))
    if study_ids is None:
        return paths
    unknown = sorted(set(study_ids) - {path.stem for path in paths})
    if unknown:
        raise ValueError(f"no such study in this project: {', '.join(unknown)}")
    return [path for path in paths if path.stem in set(study_ids)]


def _statuses() -> dict[str, int]:
    return {"verified": 0, "mismatch": 0, "unsupported": 0, "technical_failure": 0}


@dataclass
class _Tally:
    """What one study adds to the result of a run, and the sum of all of them."""
    extracted: int = 0
    partially_extracted: int = 0
    skipped: int = 0
    kept_outdated: int = 0
    unreachable: int = 0
    claims_written: int = 0
    flagged_claims: int = 0
    claims_without_number_dropped: int = 0
    claims_with_unnamed_number_dropped: int = 0
    claims_with_one_group_value_dropped: int = 0
    claim_id_collision_claims: int = 0
    verification_attempted: int = 0
    verification_evaluable: int = 0
    verify_mismatches: int = 0
    verifier_technical_failures: int = 0
    source_identity_quarantined_claims: int = 0
    documents_with_chunk_plans: int = 0
    chunks_planned: int = 0
    chunks_successful: int = 0
    chunks_failed: int = 0
    chunk_checkpoints_reused: int = 0
    source_evidence_spans: int = 0
    invalid_source_evidence_spans: int = 0
    study_metadata_conflicts: int = 0
    llm_prompt_tokens: int = 0
    llm_completion_tokens: int = 0
    llm_total_tokens: int = 0
    verification_status_counts: dict[str, int] = field(default_factory=_statuses)
    verification_cause_counts: dict[str, int] = field(default_factory=dict)
    fulltext_disposition_counts: dict[str, int] = field(default_factory=dict)
    run_claims: list = field(default_factory=list)
    needs_fulltext: list[dict] = field(default_factory=list)
    pmc_errors: list[dict] = field(default_factory=list)
    fulltext_errors: list[dict] = field(default_factory=list)
    fulltext_resolutions: list[dict] = field(default_factory=list)
    invalid_model_output: list[dict] = field(default_factory=list)
    replaced_studies: set[str] = field(default_factory=set)
    checked_studies: set[str] = field(default_factory=set)      # against their abstracts
    checked_with_model: int = 0
    check_errors: list[dict] = field(default_factory=list)

    def add(self, other: "_Tally") -> None:
        for name, more in vars(other).items():
            mine = getattr(self, name)
            if isinstance(mine, int):
                setattr(self, name, mine + more)
            elif isinstance(mine, list):
                mine.extend(more)
            elif isinstance(mine, set):
                mine.update(more)
            else:
                for key, count in more.items():
                    mine[key] = mine.get(key, 0) + count


def _abstract_check(store: Path, total: _Tally) -> dict[str, Any] | None:
    """What the checks of this run found, with the counts of all studies; None when no study
    was extracted. A finding kept for a repeat now says what the abstract says of the repeat."""
    from living_evidence.tools.fidelity.run import count_rows, load_rows, refresh_studies
    if not total.replaced_studies:
        return None
    refresh_studies(store, total.checked_studies)
    rows = load_rows(store)
    return {**count_rows(rows), "asked": total.checked_with_model,
            "this_run": count_rows([row for row in rows if row.get("study_id") in total.checked_studies]),
            "rechecked": sorted(total.checked_studies), "errors": total.check_errors}


def run_extract(store_dir: str | Path, extractor: ClaimExtractor,
                scope: str | None = None, fetch=None, api_key: str | None = None,
                sleep=None, verifier: "ClaimVerifier | None" = None,
                force_extract: bool = False, *, oa_fetch=None, openalex_fetch=None,
                pmc_cloud_fetch=None,
                unpaywall_email: str | None = None,
                on_progress: Callable = _noop,
                reextract_outdated: bool = False,
                numeric_claims_only: bool = False,
                look_online: bool = True,
                study_ids: list[str] | None = None,
                workers: int = 1,
                checker: FidelityJudge | None = None) -> dict:
    """Extract claims for every accepted study that has full text available.

    `workers` studies are read at the same time. Each is read and written by one
    worker, in one piece, so a run that stops leaves whole studies, and the chunks
    it finished, exactly as a run with one worker does. An extractor without
    `for_worker` (see `copy_for_worker`) is used by one worker only.

    With `study_ids`, only those studies, each read again in full: its saved
    answers are set aside, and its findings are replaced once the reading is done.

    With `look_online` False, a study with no full text in the store is left out
    rather than searched for, and the record of the last search
    (fulltext/status.json) stays as it is.

    With `numeric_claims_only`, a draft whose finding has no numeric value (a
    result stated in words only) is dropped before claims are built: it is not
    verified and not stored. So is a draft whose number has neither a measure nor
    an interval (`draft_number_is_unnamed`), and, in a study that compares groups,
    one group's own value (`draft_is_one_group_value`). The numbers dropped are in
    the result.

    Which studies are extracted is decided by `extraction_decision`. Studies
    extracted with an earlier version or recipe are kept unless
    `reextract_outdated` is set.

    `sleep` (injectable; defaults to the pmc module's time.sleep) paces the PMC
    retry backoff — pass a no-op in tests. If `verifier` is provided, each built
    claim is checked against the source text and a `mismatch`/`unsupported`
    verdict flags it for review (folded into extract; `None` = no verification).

    With `checker`, each study is checked against its abstract once its findings are
    saved (`check_study` in tools/fidelity/run.py): is every number the abstract
    prints among them? A check that fails leaves the study unchecked and is in the
    result; it never undoes or stops the extraction. Only a budget or cancel stop does.
    """
    store = Path(store_dir)
    study_paths = selected_studies(store, study_ids)
    protocol = protocol_context(store, scope)
    scope, protocol_cache_namespace = protocol.scope, protocol.namespace
    claims_dir = store / "claims"
    fulltext_dir = store / "fulltext"
    claims_dir.mkdir(parents=True, exist_ok=True)
    fulltext_dir.mkdir(parents=True, exist_ok=True)
    run_id, run_dir = start_run(store, "extract")
    review_overlay = Overlay.load(reviews_path(store, store.name))

    total = _Tally()
    # What the studies share: the full-text index, the claims folder, the record of repeats.
    # One study at a time looks for its text and writes its findings; the model calls
    # between the two run side by side.
    shared_files, starting = threading.Lock(), threading.Lock()
    started_studies = 0
    if copy_for_worker(extractor) is None:
        workers = 1

    on_progress({"phase": "extract", "i": 0, "n": len(study_paths)})

    def one_study(study_path: Path, extractor: ClaimExtractor) -> _Tally:
        nonlocal started_studies
        tally = _Tally()
        with starting:
            started_studies += 1
            on_progress({"phase": "extract", "i": started_studies, "n": len(study_paths),
                         "item": study_path.stem})
        study = read_node(study_path)
        old_claim_ids = set(study.claims)  # for stale-claim prune after re-extract
        with shared_files:
            resolution = resolve_fulltext(
                study, fulltext_dir, fetch, api_key, sleep=sleep,
                run_dir=run_dir, run_id=run_id, oa_fetch=oa_fetch,
                openalex_fetch=openalex_fetch,
                pmc_cloud_fetch=pmc_cloud_fetch,
                unpaywall_email=unpaywall_email, look_online=look_online)
            quarantined_claim_ids: list[str] = []
            source_identity_reset = False
            if _has_invalid_local_source(resolution):
                source_identity_reset = bool(study.claims)
                study, quarantined_claim_ids = _quarantine_prior_claims(
                    study, study_path, claims_dir, run_dir)
                tally.source_identity_quarantined_claims += len(quarantined_claim_ids)
            resolution_record = _resolution_record(
                study, resolution, quarantined_claim_ids=quarantined_claim_ids, run_id=run_id)
            tally.fulltext_resolutions.append(resolution_record)
            write_artifact(run_dir / "fulltext-resolution" / f"{study.study_id}.json",
                           resolution_record)
            if look_online:
                update_fulltext_status(fulltext_dir, [resolution_record])
        tally.fulltext_disposition_counts[resolution.disposition] = (
            tally.fulltext_disposition_counts.get(resolution.disposition, 0) + 1)
        text, source, pmcid = resolution.text, resolution.source, resolution.pmcid
        if text is None:
            entry = {"study_id": study.study_id, "pmid": study.identifiers.get("pmid"),
                     "doi": study.identifiers.get("doi"), "title": study.title,
                     "disposition": resolution.disposition}
            if resolution.disposition == "transient_error":
                tally.fulltext_errors.append(entry)
                if any(a.get("source") == "pmc" and
                       a.get("disposition") == "transient_error"
                       for a in resolution.attempts):
                    tally.pmc_errors.append(entry)  # backward-compatible PMC counter
            else:
                tally.needs_fulltext.append(entry)
            return tally
        if pmcid and "pmcid" not in study.identifiers:
            study = study.model_copy(update={"identifiers": {**study.identifiers, "pmcid": pmcid}})
            write_node(study, study_path)
        # P5 re-extraction trigger: skip a study already extracted at the current
        # schema with full text (cheap re-runs). resolve_fulltext above reads the
        # persisted local XML, so a skip costs no network on a second pass.
        # A newly verified source must replace claims derived from a prior bad or
        # absent source even when the schema version itself has not changed.
        signature_fn = getattr(extractor, "extraction_signature", None)
        extraction_signature = None
        if callable(signature_fn):
            extraction_signature = signature_fn(scope, study.title, study.study_type)
            if not isinstance(extraction_signature, str) or not extraction_signature:
                raise ValueError("extractor extraction_signature must return a non-empty string")
            extraction_signature = claims_signature(
                extraction_signature, numeric_claims_only=numeric_claims_only)
        previous_coverage = study.extraction_coverage or {}
        should_extract, reason = extraction_decision(
            study, has_fulltext=True,
            source_changed=(resolution.newly_acquired or resolution.requires_reextract or
                            source_text_changed(previous_coverage,
                                                resolution_record["source_text_sha256"])),
            recipe_current=recipe_is_current(previous_coverage, extraction_signature),
            force=(bool(study_ids) or force_extract or
                   protocol_forces(protocol, previous_coverage)),
            reextract_outdated=reextract_outdated)
        if not should_extract:
            tally.skipped += 1
            tally.kept_outdated += int(reason == KEPT_OUTDATED)
            return tally
        source_path = resolution.source_path or fulltext_dir / f"{study.study_id}.txt"
        checkpoint_root = None
        set_checkpoint_context = getattr(extractor, "set_checkpoint_context", None)
        if callable(set_checkpoint_context):
            checkpoint_root = store / "_audit" / "chunk-checkpoints" / study.study_id
            if protocol_cache_namespace:
                checkpoint_root = checkpoint_root / protocol_cache_namespace
            set_checkpoint_context(checkpoint_root, study.study_id)
            if study_ids:
                start_redo(checkpoint_root, run_id)
        started = time.perf_counter()
        try:
            drafts = extractor.extract(text, scope, study.title, study_type=study.study_type)
        except ExtractorUnreachable as exc:
            tally.unreachable += 1
            chunk_plan = getattr(extractor, "last_chunk_plan", None)
            chunk_completion = getattr(extractor, "last_chunk_completion", None)
            if chunk_plan is not None:
                write_artifact(run_dir / "chunk-plans" / f"{study.study_id}.json", chunk_plan)
                tally.documents_with_chunk_plans += 1
                tally.chunks_planned += int(chunk_plan.get("chunk_count") or 0)
            if isinstance(chunk_completion, dict):
                write_artifact(
                    run_dir / "chunk-completion" / f"{study.study_id}.json",
                    chunk_completion)
                tally.chunks_successful += int(chunk_completion.get("successful_chunks") or 0)
                tally.chunks_failed += len(chunk_completion.get("failed_chunks") or [])
                tally.chunk_checkpoints_reused += sum(
                    bool(entry.get("checkpoint_reused"))
                    for entry in (getattr(extractor, "last_trace", []) or []))
            write_artifact(run_dir / "calls" / f"extractor-{study.study_id}.json", {
                "component": "extractor", "study_id": study.study_id,
                "models": sorted({x.get("model") for x in getattr(extractor, "last_trace", [])
                                  if x.get("model")}),
                "prompt_versions": sorted({x.get("prompt_version")
                                            for x in getattr(extractor, "last_trace", [])
                                            if x.get("prompt_version")}),
                "input_reference": text_reference(source_path, text),
                "attempt": 1,
                "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                "error": str(exc), "output": None,
                "call_trace": getattr(extractor, "last_trace", []),
                "final_node_links": [],
            })
            return tally
        chunk_plan = getattr(extractor, "last_chunk_plan", None)
        chunk_completion = getattr(extractor, "last_chunk_completion", None)
        if chunk_plan is not None:
            write_artifact(run_dir / "chunk-plans" / f"{study.study_id}.json", chunk_plan)
            tally.documents_with_chunk_plans += 1
            tally.chunks_planned += int(chunk_plan.get("chunk_count") or 0)
            if not chunk_plan.get("coverage_complete"):
                tally.unreachable += 1
                write_artifact(run_dir / "calls" / f"extractor-{study.study_id}.json", {
                    "component": "extractor", "study_id": study.study_id,
                    "input_reference": text_reference(source_path, text),
                    "error": "incomplete full-document chunk coverage",
                    "call_trace": getattr(extractor, "last_trace", []),
                    "final_node_links": [],
                })
                return tally
        if isinstance(chunk_completion, dict):
            write_artifact(
                run_dir / "chunk-completion" / f"{study.study_id}.json",
                chunk_completion)
            tally.chunks_successful += int(chunk_completion.get("successful_chunks") or 0)
            tally.chunks_failed += len(chunk_completion.get("failed_chunks") or [])
            tally.chunk_checkpoints_reused += sum(
                bool(entry.get("checkpoint_reused"))
                for entry in (getattr(extractor, "last_trace", []) or []))
        metadata_conflicts = list(getattr(extractor, "last_metadata_conflicts", []) or [])
        if metadata_conflicts:
            tally.study_metadata_conflicts += len(metadata_conflicts)
            reasons = [*study.review_reasons,
                       *[f"extraction metadata conflict: {x}" for x in metadata_conflicts]]
            study = study.model_copy(update={
                "needs_review": True, "review_reasons": sorted(set(reasons)),
            })
        collision_audit: list[dict] = []
        input_ref = text_reference(source_path, text)
        trace = getattr(extractor, "last_trace", [])
        for entry in trace:
            usage = entry.get("usage") or {}
            tally.llm_prompt_tokens += int(usage.get("prompt_tokens") or 0)
            tally.llm_completion_tokens += int(usage.get("completion_tokens") or 0)
            tally.llm_total_tokens += int(usage.get("total_tokens") or 0)
        extractor_models = sorted({x.get("model") for x in trace if x.get("model")})
        extractor_backends = sorted({x.get("backend") for x in trace if x.get("backend")})
        extractor_prompt_versions = sorted(
            {x.get("prompt_version") for x in trace if x.get("prompt_version")})
        claim_drafts = drafts
        if numeric_claims_only:
            claim_drafts = [draft for draft in drafts if draft_has_number(draft)]
            tally.claims_without_number_dropped += len(drafts) - len(claim_drafts)
            named = [draft for draft in claim_drafts if not draft_number_is_unnamed(draft)]
            tally.claims_with_unnamed_number_dropped += len(claim_drafts) - len(named)
            compared = [draft for draft in named if not draft_is_one_group_value(draft)]
            tally.claims_with_one_group_value_dropped += len(named) - len(compared)
            claim_drafts = compared
        try:
            claims = build_claims(study.study_id, claim_drafts, fetched="full-text",
                                  study_key=study_content_key(study.identifiers),
                                  study_type=study.study_type, pub_types=study.pub_types,
                                  collision_audit=collision_audit, scope=scope,
                                  input_reference=input_ref,
                                  extractor_backend=" | ".join(extractor_backends) or None,
                                  extractor_model=" | ".join(extractor_models) or None,
                                  relevance_prompt_version=(
                                      " | ".join(extractor_prompt_versions) or
                                      "claim-relevance-v1"))
            synthesis = build_synthesis(drafts)
            transparency = build_transparency(drafts)
        except Exception as exc:  # noqa: BLE001
            # The model returned something no claim can be built from. That is
            # this study's failure only: keep its previous claims, make sure
            # nothing cached is reused, and carry on with the other studies.
            detail = " ".join(line.strip() for line in str(exc).splitlines()[:3])[:300]
            error = f"invalid model output: {type(exc).__name__}: {detail}"
            tally.invalid_model_output.append({
                "study_id": study.study_id, "pmid": study.identifiers.get("pmid"),
                "error": error,
                "cached_chunks_discarded": mark_chunk_checkpoints_failed(checkpoint_root, error),
            })
            write_artifact(run_dir / "calls" / f"extractor-{study.study_id}.json", {
                "component": "extractor", "study_id": study.study_id,
                "input_reference": input_ref, "attempt": 1,
                "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                "error": error, "output": drafts, "call_trace": trace,
                "final_node_links": [],
            })
            return tally
        tally.source_evidence_spans += sum(len(c.evidence) for c in claims)
        tally.invalid_source_evidence_spans += sum(
            not evidence.valid for c in claims for evidence in c.evidence)
        write_artifact(run_dir / "calls" / f"extractor-{study.study_id}.json", {
            "component": "extractor", "study_id": study.study_id,
            "models": sorted({x.get("model") for x in getattr(extractor, "last_trace", [])
                              if x.get("model")}),
            "prompt_versions": sorted({x.get("prompt_version")
                                        for x in getattr(extractor, "last_trace", [])
                                        if x.get("prompt_version")}),
            "input_reference": input_ref,
            "attempt": 1,
            "latency_ms": round((time.perf_counter() - started) * 1000, 3),
            "error": None, "output": drafts,
            "call_trace": getattr(extractor, "last_trace", []),
            "final_node_links": [f"claims/{c.claim_id}.json" for c in claims],
        })
        if collision_audit:
            write_artifact(run_dir / "quarantine" / f"{study.study_id}.json",
                           collision_audit)
        tally.claim_id_collision_claims += sum(
            any(reason.startswith("claim identity collision:")
                for reason in claim.review_reasons)
            for claim in claims
        )
        if synthesis is not None:
            study = study.model_copy(update={"synthesis": synthesis})
        if transparency is not None:
            study = study.model_copy(update={"transparency": transparency})
        metadata_source_references = [
            reference
            for draft in drafts
            for reference in (draft.get("_study_metadata_sources") or [])
            if isinstance(reference, dict)
        ]
        if metadata_source_references:
            unique_references = {
                json.dumps(reference, sort_keys=True, ensure_ascii=False): reference
                for reference in metadata_source_references
            }
            study = study.model_copy(update={
                "metadata_source_references": list(unique_references.values()),
            })
        # Complete every requested verifier/overlay operation before mutating the
        # authoritative Claim set.  This is the study-level completion gate: an
        # unexpected failure on a later Claim cannot leave an earlier new Claim
        # persisted beside the still-current legacy set.
        completed_claims = []
        for c in claims:
            if verifier is not None:
                tally.verification_attempted += 1
                claim_input_ref = {
                    **input_ref,
                    "evidence": [e.model_dump(mode="json") for e in c.evidence],
                }
                c, mismatched, technical_failure = _verify_claim(
                    c, text, verifier, input_reference=claim_input_ref)
                tally.verify_mismatches += int(mismatched)
                tally.verifier_technical_failures += int(technical_failure)
                status = c.extraction_check.status or "technical_failure"
                tally.verification_status_counts[status] = tally.verification_status_counts.get(status, 0) + 1
                cause = c.extraction_check.cause or "unclassified"
                tally.verification_cause_counts[cause] = tally.verification_cause_counts.get(cause, 0) + 1
                for entry in c.extraction_check.call_trace:
                    usage = entry.get("usage") or {}
                    tally.llm_prompt_tokens += int(usage.get("prompt_tokens") or 0)
                    tally.llm_completion_tokens += int(usage.get("completion_tokens") or 0)
                    tally.llm_total_tokens += int(usage.get("total_tokens") or 0)
                if status in ("verified", "mismatch", "unsupported") and not technical_failure:
                    tally.verification_evaluable += 1
                write_artifact(run_dir / "calls" / f"verifier-{c.claim_id}.json", {
                    "component": "verifier", "claim_id": c.claim_id,
                    "backend": c.extraction_check.backend,
                    "model": c.extraction_check.model,
                    "prompt_version": next((x.get("prompt_version")
                                            for x in c.extraction_check.call_trace
                                            if x.get("prompt_version")), None),
                    "input_reference": claim_input_ref,
                    "output": c.extraction_check.model_dump(mode="json"),
                    "attempt": c.extraction_check.attempts,
                    "latency_ms": sum(x.get("latency_ms", 0)
                                      for x in c.extraction_check.call_trace),
                    "error": (c.extraction_check.note if technical_failure else None),
                    "call_trace": c.extraction_check.call_trace,
                    "final_node_links": [f"claims/{c.claim_id}.json"],
                })
            # Reattach durable human adjudication by content identity. Extraction
            # reruns may refresh machine fields, but never silently erase it.
            c, _human_verdict = apply_to_claim(c, review_overlay)
            completed_claims.append(c)

        new_ids = [c.claim_id for c in completed_claims]
        # P5 versioning: stamp the extraction schema + study-level full-text
        # provenance (so the re-extract trigger can tell a re-run is current and
        # skip it — claims carry their own provenance; the Study did not before),
        # and bump the study version when the claim set actually changed.
        provenance = study.provenance or Provenance()
        remaining_reasons = [
            reason for reason in study.review_reasons
            if reason != _SOURCE_IDENTITY_REASON and
            not reason.startswith("partial full-document extraction:")
        ]
        coverage_status = (chunk_completion or {}).get("coverage_status", "complete")
        extraction_coverage = chunk_completion
        if extraction_signature is not None:
            extraction_coverage = {
                **(chunk_completion or {}), "coverage_status": coverage_status,
                "extraction_signature": extraction_signature,
                "source_text_sha256": resolution_record["source_text_sha256"],
            }
        if protocol.version is not None:
            # Records which protocol this study was extracted under.
            extraction_coverage = {**(extraction_coverage or {}),
                                   "protocol_version": protocol.version}
        if coverage_status == "partial":
            remaining_reasons.append(
                "partial full-document extraction: "
                f"{chunk_completion.get('successful_chunks', 0)}/"
                f"{chunk_completion.get('total_chunks', 0)} chunks successful")
        upd = {"extracted_schema_version": SCHEMA_VERSION,
               "provenance": provenance.model_copy(update={"fetched": "full-text"}),
               "review_reasons": sorted(set(remaining_reasons)),
               "needs_review": bool(remaining_reasons),
               "extraction_coverage": extraction_coverage}
        if set(new_ids) != old_claim_ids and not source_identity_reset:
            upd["version"] = study.version + 1
        study = study.model_copy(update=upd)
        with shared_files:
            # Persist only after the whole study has crossed the completion gate;
            # rollback restores every touched file if any commit step fails.
            study = _commit_claim_set(
                study, study_path, claims_dir, old_claim_ids, completed_claims)
            if checkpoint_root is not None and coverage_status == "complete":
                finish_redo(checkpoint_root)
            forget_study(store, study.study_id)
        tally.replaced_studies.add(study.study_id)
        for c in completed_claims:
            tally.run_claims.append(c)
            tally.claims_written += 1
            if c.needs_review:
                tally.flagged_claims += 1
        if coverage_status == "complete":
            try:
                with shared_files:
                    _mark_fulltext_extracted(
                        fulltext_dir, study.study_id, source_path, run_id)
            except OSError as exc:
                tally.fulltext_errors.append({
                    "study_id": study.study_id,
                    "pmid": study.identifiers.get("pmid"),
                    "doi": study.identifiers.get("doi"), "title": study.title,
                    "disposition": "transient_error",
                    "error": f"fulltext_finalize_failed: {exc}",
                })
            tally.extracted += 1
        else:
            tally.partially_extracted += 1
        if checker is not None:
            from living_evidence.tools.fidelity.run import check_study
            try:
                tally.checked_with_model += check_study(store, study.study_id, checker, lock=shared_files)
                tally.checked_studies.add(study.study_id)
            except Exception as exc:  # noqa: BLE001  the findings are saved; the check can run later
                tally.check_errors.append({"study_id": study.study_id, "pmid": study.identifiers.get("pmid"),
                                           "error": f"{type(exc).__name__}: {exc}"})
        return tally

    def next_study(study_path: Path) -> _Tally:
        return one_study(study_path, copy_for_worker(extractor) if workers > 1 else extractor)

    with side_by_side(next_study, study_paths, workers) as results:
        for of_study in results:
            total.add(of_study)

    # One finding per estimate, before the steps that cost money per finding.
    repeats = {"set_aside": 0, "conflicts": 0}
    if total.replaced_studies and active_claims_dir(store) == claims_dir:
        # One added by hand that was set aside as a repeat of a finding now gone.
        put_back_added(store, study_ids=total.replaced_studies)
        repeats = set_repeats_aside(store, study_ids=total.replaced_studies)
    abstract_check = _abstract_check(store, total) if checker is not None else None
    hierarchy = _sync_claim_hierarchy(store)
    integrity = _store_integrity(store)
    hierarchy_check = hierarchy_integrity(store)
    if hierarchy_check["failures"]:
        integrity["status"] = "fail"
        integrity["errors"].extend(hierarchy_check["failures"])
    integrity["claim_hierarchy"] = hierarchy_check
    write_artifact(run_dir / "store-integrity.json", integrity)
    result = {"studies_extracted": total.extracted,
            "studies_partially_extracted": total.partially_extracted,
            "claims": total.claims_written,
            "repeats_set_aside": repeats["set_aside"],
            "conflicts_found": repeats["conflicts"],
            "numeric_claims_only": bool(numeric_claims_only),
            "claims_without_number_dropped": total.claims_without_number_dropped,
            "claims_with_unnamed_number_dropped": total.claims_with_unnamed_number_dropped,
            "claims_with_one_group_value_dropped": total.claims_with_one_group_value_dropped,
            "flagged_claims": total.flagged_claims, "verify_mismatches": total.verify_mismatches,
            "verifier_technical_failures": total.verifier_technical_failures,
            "verification_attempted": total.verification_attempted,
            "verification_evaluable": total.verification_evaluable,
            "verification_accuracy_denominator": total.verification_evaluable,
            "verification_status_counts": total.verification_status_counts,
            "verification_cause_counts": total.verification_cause_counts,
            "claim_dispositions": disposition_counts(total.run_claims),
            "claim_id_collision_claims": total.claim_id_collision_claims,
            "claim_hierarchy": hierarchy,
            "claim_id_identical_merged": sum(
                1 for p in (run_dir / "quarantine").glob("*.json")
                for x in json.loads(p.read_text(encoding="utf-8"))
                if x.get("disposition") == "identical_merged"),
            "store_integrity_errors": len(integrity["errors"]),
            "extractor_unreachable": total.unreachable, "skipped": total.skipped,
            # Skipped studies that were extracted with an earlier version or
            # recipe; `reextract_outdated` redoes them.
            "kept_outdated": total.kept_outdated,
            "invalid_model_output": total.invalid_model_output,
            "looked_online": look_online,
            "needs_fulltext": total.needs_fulltext, "pmc_errors": total.pmc_errors,
            "fulltext_errors": total.fulltext_errors,
            "source_identity_quarantined_claims": total.source_identity_quarantined_claims,
            "documents_with_chunk_plans": total.documents_with_chunk_plans,
            "chunks_planned": total.chunks_planned,
            "chunks_successful": total.chunks_successful,
            "chunks_failed": total.chunks_failed,
            "chunk_checkpoints_reused": total.chunk_checkpoints_reused,
            "source_evidence_spans": total.source_evidence_spans,
            "invalid_source_evidence_spans": total.invalid_source_evidence_spans,
            "study_metadata_conflicts": total.study_metadata_conflicts,
            "llm_prompt_tokens": total.llm_prompt_tokens,
            "llm_completion_tokens": total.llm_completion_tokens,
            "llm_total_tokens": total.llm_total_tokens,
            "fulltext_disposition_counts": total.fulltext_disposition_counts,
            "fulltext_recovery_disposition_counts": _recovery_disposition_counts(total.fulltext_resolutions),
            "fulltext_resolutions": total.fulltext_resolutions,
            **({"abstract_check": abstract_check} if abstract_check else {}),
            "run_id": run_id}
    write_artifact(run_dir / "result.json", result)
    return result
