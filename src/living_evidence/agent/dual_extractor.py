"""Dual-extractor + judge reconciliation for EXTRACT (the /lit-extract pattern).

Two independent extractors (different model families) each draft claims; a third,
more-capable Judge LLM adjudicates — matching only scientifically equivalent estimates
and resolving per-field conflicts. Human review comes only AFTER all three: any
field the judge cannot confidently resolve (or that is low-confidence) is listed
in the claim's `_review`, which the pipeline turns into a needs_review flag.

Since 2026-12-15 the judge, by default, returns decisions only (which drafts
report the same estimate, which draft each field comes from, what to drop)
instead of rewriting every claim; the claims are assembled here from the
extractors' own drafts. Optionally a study context card (agent/study_context.py)
is read beside every chunk, and a chunk that starts inside a long table gets the
table's heading repeated beside it.

Implements the tools-layer ClaimExtractor Protocol, so the pipeline is unchanged.
Fail-OPEN: if a reviewer is unreachable it propagates (caller keeps the study
unextracted); if only the judge is unreachable we fall back to extractor A's
drafts with every field flagged for review (data kept, human alerted).
"""
from __future__ import annotations

import copy
import json
import hashlib
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from living_evidence.agent.model_call import as_access, send_chat
from living_evidence.agent.openrouter_extractor import (
    OpenRouterClaimExtractor, PROMPT_VERSION as _EXTRACTOR_PROMPT_VERSION,
)
from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.agent.study_context import OpenRouterStudyContext, card_text
from living_evidence.tools.extract.chunks import mark_chunk_checkpoints_failed
from living_evidence.tools.extract.chunks import (
    DEFAULT_MAX_CHARS, DEFAULT_MAX_CHUNKS, DEFAULT_MAX_TABLE_ESTIMATES, DEFAULT_OVERLAP_CHARS,
    ChunkPlanError, SourceChunk, anchor_draft, consolidate_drafts, plan_chunks,
    repair_draft_evidence, study_context_source, table_header_for_chunk,
)
from living_evidence.tools.extract.claims import draft_error
from living_evidence.tools.extract.extractor import ExtractorUnreachable
from living_evidence.tools.parallel import side_by_side

_JUDGE_SYSTEM = (
    "You are adjudicating two independent extractions (A and B) of claims from a "
    "paper for the evidence-synthesis protocol specified in Scope. Do not assume "
    "a disease area or treatment beyond that protocol. Produce the FINAL reconciled "
    "list of claims (grain = one atomic, contrast-specific estimate). Match A's "
    "and B's claims only when population, intervention, comparator, outcome, "
    "time frame, outcome measure, analysis population, and analysis/arm identity "
    "are compatible. Never merge merely because outcome and population match; "
    "unknown values are not evidence of equivalence. Preserve separate treatment "
    "contrasts, subgroup strata, time points, effect measures, sensitivity analyses, "
    "and multi-arm comparisons. Put analysis_id, arm_ids, shared_control_id, "
    "comparison_direction, analysis_population, estimator, time_frame, and "
    "outcome_measure in an estimate_attributes object when available. For each "
    "field pick the better-"
    "grounded value — prefer the value whose verbatim quote actually appears in "
    "the paper text. Keep the same JSON object shape as the inputs. If A and B "
    "disagree on a field and you cannot confidently resolve it, still emit your "
    "best value but add that field's name to a `_review` array on the claim; also "
    "add a field name to `_review` when its confidence is low. DROP any claim "
    "whose finding is an effect estimate the paper attributes to ANOTHER cited "
    "study (literature reviewed in the intro/background/discussion) rather than a "
    "result THIS study produced; for a case report keep only the case "
    "observation. Respond with ONLY a JSON array of the reconciled claim objects, "
    "each including `_review` (possibly empty). Preserve or adjudicate each "
    "claim_relevance object independently against Scope; never infer claim scope "
    "only from whole-study eligibility. Preserve outcome.is_primary as the paper's "
    "own designation, independently of protocol relevance or priority. "
    "Every quote must be one single, contiguous, "
    "verbatim substring of Paper text. Never paraphrase, join passages with ellipses, "
    "or copy wording only from Scope/Title; use null when no exact span exists."
)
_JUDGE_PROMPT_VERSION = "claim-reconciliation-v5-protocol-scope"

# Decisions-only judge. In the November test the judge took 61% of the fees,
# three quarters of it for writing every reconciled claim out again.
_DECISION_JUDGE_SYSTEM = (
    "You are adjudicating two independent extractions (A and B) of claims from one "
    "chunk of a paper, for the evidence-synthesis protocol specified in Scope. Do not "
    "assume a disease area or treatment beyond that protocol. Each draft has an id "
    "(A1, A2, ... from extractor A; B1, B2, ... from extractor B). Decide the FINAL "
    "list of claims (grain = one atomic, contrast-specific estimate) WITHOUT "
    "rewriting any draft: you only choose among the drafts' own values.\n"
    "1. Group the drafts that report the same estimate. Match drafts only when "
    "population, intervention, comparator, outcome, time frame, outcome measure, "
    "analysis population and analysis/arm identity are compatible. Never merge "
    "merely because outcome and population match; unknown values are not evidence of "
    "equivalence. Keep separate treatment contrasts, subgroup strata, time points, "
    "effect measures, sensitivity analyses and multi-arm comparisons as separate "
    "claims.\n"
    "2. For each final claim choose a base draft, and take a top-level field (such as "
    "population, intervention, comparator, outcome, finding, estimand, "
    "estimate_attributes, claim_relevance, rwe) from another draft of the same claim "
    "only when that draft's value is better grounded: its verbatim quote appears in "
    "Paper text and it is more complete (for example, it says what a comparator group "
    "received instead of \"control group\"). A field is taken whole: never combine an "
    "estimate from one draft with a confidence interval from another.\n"
    "3. List a field in review when the drafts disagree on it and you cannot "
    "confidently resolve it, or when its confidence is low.\n"
    "4. Drop a draft only for one of these two reasons, and give the reason. (a) The "
    "paper attributes its finding to ANOTHER cited study (literature reviewed in the "
    "introduction, background or discussion) rather than a result THIS study "
    "produced; for a case report keep only the case observation. (b) In a study that "
    "compares groups, its number is not an effect estimate comparing the groups: one "
    "group's own value (its count or percentage with the outcome, its incidence rate "
    "or cumulative incidence), or a number that describes the whole cohort without "
    "splitting it by the compared groups (how many participants in all developed an "
    "outcome, baseline characteristics, sample size, follow-up time). Never drop a "
    "draft because its outcome, population or treatment is outside Scope, or because "
    "it is a subgroup, sensitivity, secondary or safety result: every result of this "
    "study is kept, and claim_relevance records whether it is in Scope.\n"
    "5. Every draft id must appear exactly once: in one claim's \"from\", or in "
    "\"drop\".\n"
    "Respond with ONLY this JSON object: "
    '{"claims": [{"from": ["A1", "B1"], "base": "A1", "take": {"comparator": "B1"}, '
    '"review": ["finding"]}], "drop": [{"id": "B2", "reason": "..."}]}. '
    '"take", "review" and "drop" may be empty.'
)
_DECISION_JUDGE_PROMPT_VERSION = "claim-reconciliation-v9-decisions"
JUDGE_MODES = ("decisions", "rewrite")
# Review reasons that anchoring recomputes; a decided claim starts without them.
_ANCHOR_REASONS = ("unresolved source quote", "source quote normalized",
                   "source quote repaired", "missing source evidence anchor")
_CONTEXT_FILE = "_study_context.json"


class DualExtractorReconciler:
    def __init__(self, api_key: str | ModelAccess, a_model: str, b_model: str, judge_model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post,
                 *, max_chunk_chars: int = DEFAULT_MAX_CHARS,
                 overlap_chars: int = DEFAULT_OVERLAP_CHARS,
                 max_chunks: int = DEFAULT_MAX_CHUNKS,
                 max_attempts: int = 1,
                 sleep: Callable[[float], None] = time.sleep,
                 study_context: bool = False,
                 context_model: str | None = None,
                 judge_mode: str = "decisions"):
        if judge_mode not in JUDGE_MODES:
            raise ValueError(f"judge_mode must be one of {JUDGE_MODES}")
        self._access = as_access(api_key)
        self._a = OpenRouterClaimExtractor(
            self._access, a_model, post=post, max_chunk_chars=max_chunk_chars,
            overlap_chars=overlap_chars, max_chunks=max_chunks,
            max_attempts=max_attempts, sleep=sleep, label_rules=study_context)
        self._b = OpenRouterClaimExtractor(
            self._access, b_model, post=post, max_chunk_chars=max_chunk_chars,
            overlap_chars=overlap_chars, max_chunks=max_chunks,
            max_attempts=max_attempts, sleep=sleep, label_rules=study_context)
        self._judge_mode = judge_mode
        self._context_writer = (
            OpenRouterStudyContext(self._access, context_model or a_model, post=post,
                                   max_attempts=max_attempts, sleep=sleep)
            if study_context else None)
        self._context: str | None = None   # card text read beside every chunk
        self.last_study_context: dict[str, Any] | None = None
        self.last_judge_notes: list[dict[str, Any]] = []
        self._judge_model = judge_model
        self._judge_backend = self._access.backend(judge_model)
        self._post, self._sleep = post, sleep
        self._max_chunk_chars = max_chunk_chars
        self._overlap_chars = overlap_chars
        self._max_chunks = max_chunks
        self.last_trace: list[dict[str, Any]] = []
        self._last_judge_trace: list[dict[str, Any]] = []
        self.last_chunk_plan: dict[str, Any] | None = None
        self.last_metadata_conflicts: list[str] = []
        self.last_chunk_completion: dict[str, Any] | None = None
        self._extractors_at_once = 1
        self._checkpoint_dir: Path | None = None
        self._checkpoint_study_id: str | None = None
        self._checkpoint_inputs: dict[str, str | None] = {}

    def for_worker(self) -> DualExtractorReconciler:
        """A copy for one of several workers, with notes of its own about the study it
        reads. It asks a chunk's two extractors at the same time."""
        own = copy.copy(self)
        own._a, own._b = copy.copy(self._a), copy.copy(self._b)
        own._context_writer = copy.copy(self._context_writer)
        own._extractors_at_once = 2
        return own

    @property
    def judge_mode(self) -> str:
        return self._judge_mode

    @property
    def study_context(self) -> bool:
        return self._context_writer is not None

    def set_checkpoint_context(self, directory: str | Path,
                               study_id: str) -> None:
        """Select the durable per-study chunk checkpoint directory."""
        self._checkpoint_dir = Path(directory)
        self._checkpoint_study_id = study_id

    def extraction_signature(self, scope: str | None, title: str | None,
                             study_type: str | None = None) -> str:
        """Identify both extraction recipes and reconciliation, before any call."""
        recipe = {
            "signature_version": 1,
            "backend": "openrouter-dual-reconciled",
            "extractor_a": self._a.extraction_signature(scope, title, study_type),
            "extractor_b": self._b.extraction_signature(scope, title, study_type),
            "judge_model": self._judge_model,
            "extractor_prompt_version": _EXTRACTOR_PROMPT_VERSION,
            "judge_prompt_version": _JUDGE_PROMPT_VERSION,
            "judge_system": _JUDGE_SYSTEM,
            "judge_mode": self._judge_mode,
            "decision_judge_prompt_version": _DECISION_JUDGE_PROMPT_VERSION,
            "decision_judge_system": _DECISION_JUDGE_SYSTEM,
            "study_context": (self._context_writer.recipe()
                              if self._context_writer else None),
            "chunking": {
                "max_chars": self._max_chunk_chars,
                "overlap_chars": self._overlap_chars,
                "max_chunks": self._max_chunks,
                "max_table_estimates": DEFAULT_MAX_TABLE_ESTIMATES,
            },
        }
        return hashlib.sha256(json.dumps(
            recipe, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _checkpoint_signature(self) -> str:
        payload = {
            "extraction_signature": self.extraction_signature(
                self._checkpoint_inputs.get("scope"),
                self._checkpoint_inputs.get("title"),
                self._checkpoint_inputs.get("study_type")),
            "study_id": self._checkpoint_study_id,
        }
        if self._context_writer is not None:
            # The card read beside the chunks is part of what produced them.
            payload["study_context_sha256"] = (
                hashlib.sha256(self._context.encode("utf-8")).hexdigest()
                if self._context else None)
        return hashlib.sha256(json.dumps(
            payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _checkpoint_path(self, chunk: SourceChunk) -> Path | None:
        if self._checkpoint_dir is None:
            return None
        return self._checkpoint_dir / f"{chunk.chunk_id}.json"

    def _load_chunk_checkpoint(self, chunk: SourceChunk) -> list[dict[str, Any]] | None:
        path = self._checkpoint_path(chunk)
        if path is None or not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError):
            return None
        if payload.get("status") != "success":
            return None
        if payload.get("signature") != self._checkpoint_signature():
            return None
        reference = payload.get("chunk") or {}
        if (reference.get("chunk_id") != chunk.chunk_id or
                reference.get("document_sha256") != chunk.document_sha256 or
                reference.get("start_char") != chunk.start_char or
                reference.get("end_char") != chunk.end_char):
            return None
        drafts = payload.get("drafts")
        if not isinstance(drafts, list) or not all(isinstance(x, dict) for x in drafts):
            return None
        # Versions before the draft check could cache an unusable response as a
        # success. Never reuse one: the chunk is extracted again instead.
        if self._invalid_draft_reason(drafts):
            return None
        return drafts

    def _invalid_draft_reason(self, drafts: list[dict[str, Any]]) -> str | None:
        """Name the first draft no claim can be built from, or None if all are usable."""
        study_type = self._checkpoint_inputs.get("study_type")
        for index, draft in enumerate(drafts, 1):
            problem = draft_error(draft, study_type)
            if problem:
                return f"draft {index} of {len(drafts)}: {problem}"
        return None

    def _save_chunk_checkpoint(self, chunk: SourceChunk, *, status: str,
                               drafts: list[dict[str, Any]] | None,
                               call_trace: list[dict[str, Any]],
                               error: str | None = None) -> None:
        path = self._checkpoint_path(chunk)
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "study_id": self._checkpoint_study_id,
            "signature": self._checkpoint_signature(),
            "status": status,
            "chunk": chunk.reference(),
            "drafts": drafts,
            "call_trace": call_trace,
            "error": error,
            "updated_at_epoch": time.time(),
        }
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(path)

    # --- study context card -------------------------------------------------
    def _context_path(self) -> Path | None:
        return None if self._checkpoint_dir is None else self._checkpoint_dir / _CONTEXT_FILE

    def _cached_card(self, source: str, title: str | None) -> dict[str, Any] | None:
        path = self._context_path()
        if path is None or self._context_writer is None or not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(payload, dict) or (
                payload.get("signature") != self._context_writer.signature(source, title)):
            return None
        card = payload.get("card")
        return card if isinstance(card, dict) and card else None

    def _save_card(self, source: str, title: str | None, card: dict[str, Any],
                   trace: dict[str, Any]) -> None:
        path = self._context_path()
        if path is None or self._context_writer is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"schema_version": 1, "study_id": self._checkpoint_study_id,
                   "signature": self._context_writer.signature(source, title),
                   "card": card, "trace": trace, "updated_at_epoch": time.time()}
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def _prepare_context(self, full_text: str | None, title: str | None, *,
                         call_model: bool) -> None:
        """Set the card read beside every chunk: from the cache, or with one call.

        A card that cannot be written fails the study (ExtractorUnreachable), so
        the next run tries again; extracting without it would store vague labels
        that a later run treats as current."""
        self._context = None
        self.last_study_context = None
        if self._context_writer is None:
            return
        source = study_context_source(full_text)
        card = self._cached_card(source, title)
        if card is not None:
            self.last_trace.append({
                "role": "study_context", "backend": "local", "model": None,
                "prompt_version": None, "attempt": 0, "latency_ms": 0, "error": None,
                "output": None, "checkpoint_reused": True,
            })
        elif call_model:
            try:
                card, trace = self._context_writer.write(source, title)
            except ExtractorUnreachable:
                self.last_trace.append(self._context_writer.last_failure_trace or {
                    "role": "study_context", "error": "study context card failed"})
                raise
            self.last_trace.append(trace)
            self._save_card(source, title, card, trace)
        self.last_study_context = card
        self._context = card_text(card)

    def context_work(self, full_text: str | None, title: str | None
                     ) -> dict[str, Any] | None:
        """What the card would cost: characters sent and whether a cached card
        would be reused. None when no card is written. Calls no model."""
        if self._context_writer is None:
            return None
        source = study_context_source(full_text)
        return {"chars": len(source),
                "cached": self._cached_card(source, title) is not None}

    def _chunk_context(self, full_text: str | None, chunk: SourceChunk) -> str | None:
        """What the extractors and the judge read beside one chunk."""
        parts = []
        if self._context:
            parts.append(
                "STUDY CONTEXT (from this paper's abstract and methods; use it to write "
                "complete labels, do not extract claims from it):\n" + self._context)
        header = table_header_for_chunk(full_text, chunk)
        if header:
            parts.append(
                "TABLE HEADING (this chunk continues a table that starts earlier; its "
                "label, caption and first rows are repeated here for reading only, "
                "quote only from Paper text):\n" + header)
        return "\n\n".join(parts) or None

    def chunk_work(self, full_text: str | None, scope: str | None, title: str | None,
                   study_type: str | None = None) -> list[dict[str, Any]]:
        """What extract() would send for this document, without calling a model:
        one entry per chunk, with its size and whether a cached result would be
        reused instead of a call. Raises ChunkPlanError if it cannot be chunked."""
        self._checkpoint_inputs = {
            "scope": scope, "title": title, "study_type": study_type,
        }
        self._prepare_context(full_text, title, call_model=False)
        plan = plan_chunks(
            full_text, max_chars=self._max_chunk_chars,
            overlap_chars=self._overlap_chars, max_chunks=self._max_chunks)
        return [{"chunk_id": chunk.chunk_id,
                 "chars": chunk.end_char - chunk.start_char,
                 "cached": self._load_chunk_checkpoint(chunk) is not None}
                for chunk in plan.chunks]

    def extract(self, full_text: str | None, scope: str | None,
                title: str | None, study_type: str | None = None) -> list[dict[str, Any]]:
        self.last_trace = []
        self.last_chunk_completion = None
        self.last_judge_notes = []
        # Source text alone does not identify an extraction: Scope changes
        # relevance and study_type changes the extraction contract. Include the
        # supplied inputs even when callers reuse the same checkpoint directory.
        self._checkpoint_inputs = {
            "scope": scope, "title": title, "study_type": study_type,
        }
        try:
            plan = plan_chunks(
                full_text, max_chars=self._max_chunk_chars,
                overlap_chars=self._overlap_chars, max_chunks=self._max_chunks)
        except (ChunkPlanError, ValueError) as exc:
            self.last_chunk_plan = {
                "coverage_complete": False, "error": str(exc),
                "characters": len(full_text or ""),
            }
            self.last_trace = [{
                "role": "chunk_planner", "backend": "deterministic",
                "model": None, "prompt_version": None, "attempt": 0,
                "latency_ms": 0, "error": str(exc), "output": None,
            }]
            raise ExtractorUnreachable(f"chunk plan failed: {exc}") from exc
        self.last_chunk_plan = plan.manifest()
        self._prepare_context(full_text, title, call_model=bool(plan.chunks))
        collected: list[dict[str, Any]] = []
        successful_chunk_ids: list[str] = []
        failed_chunks: list[dict[str, Any]] = []
        for chunk in plan.chunks:
            cached = self._load_chunk_checkpoint(chunk)
            if cached is not None:
                collected.extend(cached)
                successful_chunk_ids.append(chunk.chunk_id)
                self.last_trace.append({
                    "role": "chunk_checkpoint", "backend": "local",
                    "model": None, "prompt_version": None, "attempt": 0,
                    "latency_ms": 0, "error": None, "output": None,
                    "chunk": chunk.reference(), "checkpoint_reused": True,
                })
                continue
            chunk_trace_start = len(self.last_trace)
            context = self._chunk_context(full_text, chunk)
            # Both extractors are asked even when the first fails: a chunk is lost
            # only when neither gives a usable answer.
            answers: dict[str, list[dict[str, Any]] | None] = {}
            errors: dict[str, str] = {}

            def ask(extractor: OpenRouterClaimExtractor):
                extractor.last_trace = []
                try:
                    return extractor.extract_chunk(
                        chunk, scope, title, study_type=study_type, context=context), None
                except ExtractorUnreachable as exc:
                    return None, exc
            with side_by_side(ask, (self._a, self._b), self._extractors_at_once) as replies:
                for role, extractor, (reply, failure) in zip(
                        ("extractor_a", "extractor_b"), (self._a, self._b), replies):
                    if failure is not None:
                        trace = extractor.last_trace[-1] if extractor.last_trace else {
                            "error": f"{role.replace('_', ' ')} failed without trace",
                            "chunk": chunk.reference()}
                        self.last_trace.append({**trace, "role": role})
                        answers[role], errors[role] = None, str(failure)
                        continue
                    answers[role], found_trace = reply
                    self.last_trace.append({**found_trace, "role": role})
            if len(errors) == 2:
                error = "; ".join(f"{role}: {text}" for role, text in errors.items())
                self._save_chunk_checkpoint(
                    chunk, status="failure", drafts=None,
                    call_trace=self.last_trace[chunk_trace_start:], error=error)
                failed_chunks.append({
                    "chunk_id": chunk.chunk_id, "ordinal": chunk.ordinal,
                    "error": error,
                })
                continue
            drafts_a, drafts_b = answers["extractor_a"], answers["extractor_b"]
            single = None if not errors else ("extractor_b" if drafts_a is None else "extractor_a")

            judge_started = time.perf_counter()
            self._last_judge_trace = []
            try:
                if single is not None:
                    # One extractor gave no usable answer for this chunk. Keep the
                    # other's drafts with every scientific field flagged for review;
                    # there is nothing for the judge to compare.
                    failed_role = next(iter(errors))
                    self.last_trace.append({
                        "role": "single_extractor", "backend": "deterministic", "model": None,
                        "prompt_version": None, "attempt": 0, "latency_ms": 0, "error": None,
                        "output": None, "chunk": chunk.reference(), "kept": single,
                        "failed": failed_role, "failure": errors[failed_role][:500],
                    })
                    chunk_drafts = [
                        {**d, "_review": sorted(set([
                            *list(d.get("_review") or []), *_all_field_names(d)]))}
                        for d in (drafts_b if drafts_a is None else drafts_a)
                    ]
                else:
                    try:
                        final, judge_trace = self._judge(chunk, scope, title, drafts_a, drafts_b,
                                                         context=context)
                        self.last_trace.extend(judge_trace)
                        chunk_drafts = [anchor_draft(d, chunk) for d in final]
                    except ExtractorUnreachable as exc:
                        self.last_trace.extend(self._last_judge_trace or [{
                            "role": "judge", "backend": self._judge_backend, "model": self._judge_model,
                            "prompt_version": _JUDGE_PROMPT_VERSION, "attempt": 1,
                            "latency_ms": round((time.perf_counter() - judge_started) * 1000, 3),
                            "error": str(exc)[:500], "output": None, "chunk": chunk.reference(),
                        }])
                        # Judge down: keep A's chunk drafts, flagging all scientific fields.
                        chunk_drafts = [
                            {**d, "_review": sorted(set([
                                *list(d.get("_review") or []), *_all_field_names(d)]))}
                            for d in drafts_a
                        ]
                invalid = self._invalid_draft_reason(chunk_drafts)
            except Exception as exc:  # noqa: BLE001
                # Whatever went wrong while shaping the models' answers into
                # drafts, the answer is what is unusable, not the run.
                invalid = f"{type(exc).__name__}: {str(exc)[:200]}"
            if invalid:
                # A response no claim can be built from is a failed chunk, not a
                # success: it is recorded, never cached for reuse, and retried on
                # the next run. The raw responses stay in the call trace.
                error = f"invalid model output: {invalid}"
                self._save_chunk_checkpoint(
                    chunk, status="failure", drafts=None,
                    call_trace=self.last_trace[chunk_trace_start:], error=error)
                failed_chunks.append({
                    "chunk_id": chunk.chunk_id, "ordinal": chunk.ordinal,
                    "error": error,
                })
                continue
            collected.extend(chunk_drafts)
            successful_chunk_ids.append(chunk.chunk_id)
            self._save_chunk_checkpoint(
                chunk, status="success", drafts=chunk_drafts,
                call_trace=self.last_trace[chunk_trace_start:])
        total_chunks = len(plan.chunks)
        successful_chunks = len(successful_chunk_ids)
        self.last_chunk_completion = {
            "coverage_status": ("complete" if successful_chunks == total_chunks
                                else "partial" if successful_chunks else "failed"),
            "total_chunks": total_chunks,
            "successful_chunks": successful_chunks,
            "failed_chunks": failed_chunks,
            "successful_chunk_ids": successful_chunk_ids,
            "document_sha256": plan.document_sha256,
        }
        if not successful_chunk_ids and plan.chunks:
            raise ExtractorUnreachable(
                f"all {total_chunks} source chunks failed extraction")
        try:
            final, conflicts = consolidate_drafts(collected)
            final = [repair_draft_evidence(draft, plan, full_text or "")
                     for draft in final]
        except Exception as exc:  # noqa: BLE001
            # Drafts that are each usable but cannot be merged are still an
            # unusable answer for this study. Do not leave them cached.
            error = f"invalid model output: {type(exc).__name__}: {str(exc)[:200]}"
            mark_chunk_checkpoints_failed(self._checkpoint_dir, error)
            raise ExtractorUnreachable(error) from exc
        self.last_metadata_conflicts = conflicts
        return final

    def _judge(self, chunk: SourceChunk, scope, title, drafts_a, drafts_b,
               context: str | None = None
               ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        text = chunk.text
        decisions = self._judge_mode == "decisions"
        head = (
            f"Scope: {scope or '(none)'}\n\nTitle: {title or '(no title)'}\n\n"
            + (f"{context}\n\n" if context else "")
            + f"Source chunk: {chunk.chunk_id} ({chunk.ordinal})\n"
            f"Section: {chunk.section or '(unknown)'}\n\n"
            f"Paper text:\n{text or '(no text)'}\n\n"
        )
        if decisions:
            # Provenance (_source_evidence etc.) is recomputed after the judge;
            # leaving it out keeps the judge's input small.
            drafts = {**{f"A{i}": _public(d) for i, d in enumerate(drafts_a, 1)},
                      **{f"B{i}": _public(d) for i, d in enumerate(drafts_b, 1)}}
            user = head + f"Drafts:\n{json.dumps(drafts)}\n\nReturn the decision object."
            system, version = _DECISION_JUDGE_SYSTEM, _DECISION_JUDGE_PROMPT_VERSION
        else:
            user = head + (
                f"Extractor A claims:\n{json.dumps(drafts_a)}\n\n"
                f"Extractor B claims:\n{json.dumps(drafts_b)}\n\n"
                "Reconcile into the final JSON array."
            )
            system, version = _JUDGE_SYSTEM, _JUDGE_PROMPT_VERSION
        payload = {
            "model": self._judge_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
        }
        started = time.perf_counter()

        def failure(error: str, raw: bytes | None) -> list[dict[str, Any]]:
            return [{
                "role": "judge", "backend": self._judge_backend, "model": self._judge_model,
                "prompt_version": version, "attempt": 1,
                "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                "error": error[:500],
                "output": raw.decode("utf-8", "replace")[:2000] if raw is not None else None,
                "chunk": chunk.reference(),
            }]

        try:
            raw = send_chat(self._post, self._access, payload, sleep=self._sleep)
        except (OSError, ValueError) as exc:
            self._last_judge_trace = failure(str(exc), None)
            raise ExtractorUnreachable(f"judge network error: {exc}") from exc
        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise TypeError("reconciliation response content is not text")
            final = _json_value(content) if decisions else json.loads(_strip_fences(content))
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            self._last_judge_trace = failure(str(exc), raw)
            raise ExtractorUnreachable(f"unparseable judge response: {exc}") from exc
        notes: dict[str, Any] | None = None
        if _is_decision(final):
            try:
                result, notes = apply_judge_decisions(final, drafts_a, drafts_b)
            except TypeError as exc:
                self._last_judge_trace = failure(str(exc), raw)
                raise ExtractorUnreachable(f"unusable judge decisions: {exc}") from exc
            self.last_judge_notes.append({"chunk_id": chunk.chunk_id, **notes})
        elif isinstance(final, list):
            # Full reconciled claims: the "rewrite" judge, or a decisions judge
            # that answered in the older format. Either way usable.
            result = [d for d in final if isinstance(d, dict)]
        else:
            message = "judge did not return a JSON array or decision object"
            self._last_judge_trace = failure(message, raw)
            raise ExtractorUnreachable(message)
        trace = [{
            "role": "judge", "backend": self._judge_backend, "model": self._judge_model,
            "prompt_version": version, "attempt": 1,
            "latency_ms": round((time.perf_counter() - started) * 1000, 3),
            "error": None, "output": final, "chunk": chunk.reference(),
            "usage": data.get("usage") if isinstance(data, dict) else None,
            "judge_answer": "decisions" if notes is not None else "claims",
            **({"decision_notes": notes} if notes is not None else {}),
        }]
        self._last_judge_trace = trace
        return result, trace


def _public(draft: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in draft.items() if not k.startswith("_")}


def _json_value(text: str) -> Any:
    """The judge's answer in a model reply: the whole reply when it is JSON (fences
    ok), else the first decision object or claim array found inside it.

    The judge sometimes writes its reasoning first and the answer after it, in a
    fenced block: "A1 & B1: same outcome (HR 0.63 [0.58-0.68]) ... ```json {...}```".
    Reading from the reply's first bracket then failed on the reasoning; the chunk
    kept extractor A's drafts unjudged, and the results the judge had decided to
    drop (another study's findings) stayed in (2026-12-19, 2 of 35 chunks). A stray
    array in the reasoning, such as a reference "[14]", must not pass for the answer
    either: it would silently empty the chunk. So every bracket is tried in order and
    only a value with the answer's shape is taken."""
    cleaned = _strip_fences(text).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as first_error:
        decoder = json.JSONDecoder()
        for match in re.finditer(r"[\[{]", cleaned):
            try:
                value, _end = decoder.raw_decode(cleaned[match.start():])
            except json.JSONDecodeError:
                continue
            if _has_answer_shape(value):
                return value
        raise first_error


def _has_answer_shape(value: Any) -> bool:
    """A decision object ({"claims": [...], "drop": [...]}) or a non-empty array of
    objects (decision items, or full claims from a judge answering the older way)."""
    if isinstance(value, dict):
        return isinstance(value.get("claims"), list)
    return (isinstance(value, list) and bool(value)
            and all(isinstance(x, dict) for x in value))


def _is_decision(value: Any) -> bool:
    if isinstance(value, dict):
        return True
    return (isinstance(value, list) and bool(value)
            and all(isinstance(x, dict) and "from" in x for x in value))


def _ids(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [x for x in value if isinstance(x, str)]
    return []


def apply_judge_decisions(decision: Any, drafts_a: list[dict[str, Any]],
                          drafts_b: list[dict[str, Any]]
                          ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build the final claims of one chunk from the judge's decisions.

    Every value comes from an extractor's own draft: a decided claim is a copy
    of its base draft, with whole fields taken from another draft of the same
    claim. A draft the judge neither used nor dropped is kept with every field
    flagged for review, so an incomplete answer loses nothing silently.
    Returns (claims, notes). Raises TypeError for an answer of the wrong shape.
    """
    if isinstance(decision, list):
        items, drops = decision, []
    elif isinstance(decision, dict):
        items, drops = decision.get("claims"), decision.get("drop") or []
    else:
        raise TypeError(f"decision is {type(decision).__name__}")
    if not isinstance(items, list) or not isinstance(drops, list):
        raise TypeError("decision needs a 'claims' list and a 'drop' list")
    index = {**{f"A{i}": d for i, d in enumerate(drafts_a, 1)},
             **{f"B{i}": d for i, d in enumerate(drafts_b, 1)}}
    claims: list[dict[str, Any]] = []
    used: set[str] = set()
    unknown: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        named = _ids(item.get("from"))
        unknown.extend(i for i in named if i not in index)
        ids = list(dict.fromkeys(i for i in named if i in index))
        if not ids:
            continue
        base = item.get("base") if item.get("base") in ids else ids[0]
        claim = copy.deepcopy(index[base])
        review = {r for r in (claim.get("_review") or [])
                  if isinstance(r, str) and not r.startswith(_ANCHOR_REASONS)}
        take = item.get("take") if isinstance(item.get("take"), dict) else {}
        for field, source in take.items():
            if not isinstance(field, str) or field.startswith("_") or source == base:
                continue
            if source in ids and field in index[source]:
                claim[field] = copy.deepcopy(index[source][field])
            else:
                review.add(field)
        review.update(r for r in _ids(item.get("review")) if not r.startswith("_"))
        claim["_review"] = sorted(review)
        claims.append(claim)
        used.update(ids)
    dropped = []
    for drop in drops:
        draft_id = drop.get("id") if isinstance(drop, dict) else drop
        if isinstance(draft_id, str) and draft_id in index and draft_id not in used:
            used.add(draft_id)
            dropped.append({"id": draft_id,
                            "reason": drop.get("reason") if isinstance(drop, dict) else None})
    unaccounted = [i for i in index if i not in used]
    for draft_id in unaccounted:
        draft = copy.deepcopy(index[draft_id])
        draft["_review"] = sorted(set([*list(draft.get("_review") or []),
                                       *_all_field_names(draft)]))
        claims.append(draft)
    return claims, {"drafts": len(index), "claims": len(claims), "dropped": dropped,
                    "unaccounted": unaccounted, "unknown_ids": unknown}


def _all_field_names(draft: dict[str, Any]) -> list[str]:
    return [k for k in draft.keys() if not k.startswith("_")]
