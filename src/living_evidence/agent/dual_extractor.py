"""Dual-extractor + judge reconciliation for EXTRACT (the /lit-extract pattern).

Two independent extractors (different model families) each draft claims; a third,
more-capable Judge LLM adjudicates — matching only scientifically equivalent estimates
and resolving per-field conflicts. Human review comes only AFTER all three: any
field the judge cannot confidently resolve (or that is low-confidence) is listed
in the claim's `_review`, which the pipeline turns into a needs_review flag.

Implements the tools-layer ClaimExtractor Protocol, so the pipeline is unchanged.
Fail-OPEN: if a reviewer is unreachable it propagates (caller keeps the study
unextracted); if only the judge is unreachable we fall back to extractor A's
drafts with every field flagged for review (data kept, human alerted).
"""
from __future__ import annotations

import json
import hashlib
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from living_evidence.agent.openrouter_extractor import (
    OpenRouterClaimExtractor, PROMPT_VERSION as _EXTRACTOR_PROMPT_VERSION, _ENDPOINT,
)
from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.tools.extract.chunks import mark_chunk_checkpoints_failed
from living_evidence.tools.extract.chunks import (
    DEFAULT_MAX_CHARS, DEFAULT_MAX_CHUNKS, DEFAULT_OVERLAP_CHARS,
    ChunkPlanError, SourceChunk, anchor_draft, consolidate_drafts, plan_chunks,
    repair_draft_evidence,
)
from living_evidence.tools.extract.claims import draft_error
from living_evidence.tools.extract.extractor import ExtractorUnreachable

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


class DualExtractorReconciler:
    def __init__(self, api_key: str, a_model: str, b_model: str, judge_model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post,
                 *, max_chunk_chars: int = DEFAULT_MAX_CHARS,
                 overlap_chars: int = DEFAULT_OVERLAP_CHARS,
                 max_chunks: int = DEFAULT_MAX_CHUNKS,
                 max_attempts: int = 1,
                 sleep: Callable[[float], None] = time.sleep):
        self._a = OpenRouterClaimExtractor(
            api_key, a_model, post=post, max_chunk_chars=max_chunk_chars,
            overlap_chars=overlap_chars, max_chunks=max_chunks,
            max_attempts=max_attempts, sleep=sleep)
        self._b = OpenRouterClaimExtractor(
            api_key, b_model, post=post, max_chunk_chars=max_chunk_chars,
            overlap_chars=overlap_chars, max_chunks=max_chunks,
            max_attempts=max_attempts, sleep=sleep)
        self._api_key = api_key
        self._judge_model = judge_model
        self._post = post
        self._max_chunk_chars = max_chunk_chars
        self._overlap_chars = overlap_chars
        self._max_chunks = max_chunks
        self.last_trace: list[dict[str, Any]] = []
        self._last_judge_trace: list[dict[str, Any]] = []
        self.last_chunk_plan: dict[str, Any] | None = None
        self.last_metadata_conflicts: list[str] = []
        self.last_chunk_completion: dict[str, Any] | None = None
        self._checkpoint_dir: Path | None = None
        self._checkpoint_study_id: str | None = None
        self._checkpoint_inputs: dict[str, str | None] = {}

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
            "chunking": {
                "max_chars": self._max_chunk_chars,
                "overlap_chars": self._overlap_chars,
                "max_chunks": self._max_chunks,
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

    def chunk_work(self, full_text: str | None, scope: str | None, title: str | None,
                   study_type: str | None = None) -> list[dict[str, Any]]:
        """What extract() would send for this document, without calling a model:
        one entry per chunk, with its size and whether a cached result would be
        reused instead of a call. Raises ChunkPlanError if it cannot be chunked."""
        self._checkpoint_inputs = {
            "scope": scope, "title": title, "study_type": study_type,
        }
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
            self._a.last_trace = []
            try:
                drafts_a, trace_a = self._a.extract_chunk(
                    chunk, scope, title, study_type=study_type)
            except ExtractorUnreachable as exc:
                trace = self._a.last_trace[-1] if self._a.last_trace else {
                    "error": "extractor A failed without trace", "chunk": chunk.reference()}
                self.last_trace.append({**trace, "role": "extractor_a"})
                failure_trace = self.last_trace[chunk_trace_start:]
                self._save_chunk_checkpoint(
                    chunk, status="failure", drafts=None,
                    call_trace=failure_trace, error=str(exc))
                failed_chunks.append({
                    "chunk_id": chunk.chunk_id, "ordinal": chunk.ordinal,
                    "error": str(exc),
                })
                continue
            self.last_trace.append({**trace_a, "role": "extractor_a"})
            self._b.last_trace = []
            try:
                drafts_b, trace_b = self._b.extract_chunk(
                    chunk, scope, title, study_type=study_type)
            except ExtractorUnreachable as exc:
                trace = self._b.last_trace[-1] if self._b.last_trace else {
                    "error": "extractor B failed without trace", "chunk": chunk.reference()}
                self.last_trace.append({**trace, "role": "extractor_b"})
                failure_trace = self.last_trace[chunk_trace_start:]
                self._save_chunk_checkpoint(
                    chunk, status="failure", drafts=None,
                    call_trace=failure_trace, error=str(exc))
                failed_chunks.append({
                    "chunk_id": chunk.chunk_id, "ordinal": chunk.ordinal,
                    "error": str(exc),
                })
                continue
            self.last_trace.append({**trace_b, "role": "extractor_b"})

            judge_started = time.perf_counter()
            self._last_judge_trace = []
            try:
                try:
                    final, judge_trace = self._judge(chunk, scope, title, drafts_a, drafts_b)
                    self.last_trace.extend(judge_trace)
                    chunk_drafts = [anchor_draft(d, chunk) for d in final]
                except ExtractorUnreachable as exc:
                    self.last_trace.extend(self._last_judge_trace or [{
                        "role": "judge", "backend": "openrouter", "model": self._judge_model,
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

    def _judge(self, chunk: SourceChunk, scope, title, drafts_a, drafts_b
               ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        text = chunk.text
        user = (
            f"Scope: {scope or '(none)'}\n\nTitle: {title or '(no title)'}\n\n"
            f"Source chunk: {chunk.chunk_id} ({chunk.ordinal})\n"
            f"Section: {chunk.section or '(unknown)'}\n\n"
            f"Paper text:\n{text or '(no text)'}\n\n"
            f"Extractor A claims:\n{json.dumps(drafts_a)}\n\n"
            f"Extractor B claims:\n{json.dumps(drafts_b)}\n\n"
            "Reconcile into the final JSON array."
        )
        payload = json.dumps({
            "model": self._judge_model,
            "messages": [
                {"role": "system", "content": _JUDGE_SYSTEM},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
        }).encode()
        headers = {"Authorization": f"Bearer {self._api_key}",
                   "Content-Type": "application/json"}
        started = time.perf_counter()
        try:
            raw = self._post(_ENDPOINT, headers, payload)
        except (OSError, ValueError) as exc:
            self._last_judge_trace = [{
                "role": "judge", "backend": "openrouter", "model": self._judge_model,
                "prompt_version": _JUDGE_PROMPT_VERSION, "attempt": 1,
                "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                "error": str(exc)[:500], "output": None, "chunk": chunk.reference(),
            }]
            raise ExtractorUnreachable(f"judge network error: {exc}") from exc
        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise TypeError("reconciliation response content is not text")
            final = json.loads(_strip_fences(content))
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            self._last_judge_trace = [{
                "role": "judge", "backend": "openrouter", "model": self._judge_model,
                "prompt_version": _JUDGE_PROMPT_VERSION, "attempt": 1,
                "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                "error": str(exc)[:500],
                "output": raw.decode("utf-8", "replace")[:2000],
                "chunk": chunk.reference(),
            }]
            raise ExtractorUnreachable(f"unparseable judge response: {exc}") from exc
        if not isinstance(final, list):
            self._last_judge_trace = [{
                "role": "judge", "backend": "openrouter", "model": self._judge_model,
                "prompt_version": _JUDGE_PROMPT_VERSION, "attempt": 1,
                "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                "error": "judge did not return a JSON array",
                "output": raw.decode("utf-8", "replace")[:2000],
                "chunk": chunk.reference(),
            }]
            raise ExtractorUnreachable("judge did not return a JSON array")
        result = [d for d in final if isinstance(d, dict)]
        trace = [{
            "role": "judge", "backend": "openrouter", "model": self._judge_model,
            "prompt_version": _JUDGE_PROMPT_VERSION, "attempt": 1,
            "latency_ms": round((time.perf_counter() - started) * 1000, 3),
            "error": None, "output": final, "chunk": chunk.reference(),
            "usage": data.get("usage") if isinstance(data, dict) else None,
        }]
        self._last_judge_trace = trace
        return result, trace


def _all_field_names(draft: dict[str, Any]) -> list[str]:
    return [k for k in draft.keys() if not k.startswith("_")]
