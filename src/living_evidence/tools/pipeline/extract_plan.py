"""Dry run for extraction: what a run would send to the models and what that
would cost, worked out from what is on disk.

Nothing here calls a model, uses the network or writes a file. The decision for
each study is the same function the real run uses (`extraction_decision`), so
the plan and the run cannot disagree about which studies are extracted. Two
things a real run does are outside the plan and are said so in its summary:
it looks online for full text the store does not have yet, and it verifies
however many claims the models actually return.
"""
from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from living_evidence.tools.cost.estimate import estimate_check, estimate_extraction
from living_evidence.tools.cost.prices import PriceTable
from living_evidence.tools.extract.chunks import ChunkPlanError, plan_chunks, redo_started
from living_evidence.tools.extract.extractor import ExtractorUnreachable
from living_evidence.tools.pipeline.extract_run import (
    KEPT_OUTDATED, extraction_decision, fulltext_extraction_pending, local_fulltext,
    claims_signature, protocol_context, protocol_forces, recipe_is_current, selected_studies,
    source_text_changed,
)
from living_evidence.tools.schema.mdio import read_node


def _chunk_work(extractor, checkpoint_root: Path, study, text: str,
                scope: str | None) -> list[dict[str, Any]]:
    """Size of each chunk and whether a cached result would be reused."""
    describe = getattr(extractor, "chunk_work", None)
    if callable(describe):
        set_context = getattr(extractor, "set_checkpoint_context", None)
        if callable(set_context):
            set_context(checkpoint_root, study.study_id)
        return describe(text, scope, study.title, study_type=study.study_type)
    plan = plan_chunks(text)
    return [{"chunk_id": c.chunk_id, "chars": c.end_char - c.start_char, "cached": False}
            for c in plan.chunks]


def check_work(study) -> dict[str, int]:
    """What decides whether the check of a study against its abstract needs a model."""
    from living_evidence.tools.fidelity.numbers import read_numbers
    numbers = [n for n in read_numbers(study.title, study.body) if n["kind"] != "one_group"]
    return {"chars": len(study.title or "") + len(study.body or ""), "numbers": len(numbers),
            "without_interval": sum(n["low"] is None for n in numbers)}


def plan_extract(store_dir: str | Path, extractor, scope: str | None = None, *,
                 force_extract: bool = False,
                 reextract_outdated: bool = False,
                 numeric_claims_only: bool = False,
                 study_ids: list[str] | None = None) -> dict[str, Any]:
    """List the studies a run would extract, with the chunks it would send. With
    `study_ids`, only those, read again in full whether or not anything changed."""
    store = Path(store_dir)
    protocol = protocol_context(store, scope)
    scope, namespace = protocol.scope, protocol.namespace
    fulltext_dir = store / "fulltext"
    signature_fn = getattr(extractor, "extraction_signature", None)

    would_extract: list[dict[str, Any]] = []
    cannot_chunk: list[dict[str, Any]] = []
    chunk_chars: list[int] = []        # chunks that would be sent to the extraction models
    chunk_chars_all: list[int] = []    # every chunk of a listed study: its claims get verified
    context_chars: list[int] = []      # study context cards that would be written
    checks: list[dict[str, int]] = []  # the check of each listed study against its abstract
    up_to_date = kept_outdated = no_local_fulltext = studies = 0

    for study_path in selected_studies(store, study_ids):
        study = read_node(study_path)
        studies += 1
        text = (local_fulltext(fulltext_dir, study.study_id, study=study)
                if fulltext_dir.is_dir() else None)
        if text is None:
            no_local_fulltext += 1
            continue
        signature = claims_signature(
            signature_fn(scope, study.title, study.study_type) if callable(signature_fn) else None,
            numeric_claims_only=numeric_claims_only)
        previous = study.extraction_coverage or {}
        text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        should_extract, reason = extraction_decision(
            study, has_fulltext=True,
            source_changed=(source_text_changed(previous, text_hash) or
                            fulltext_extraction_pending(fulltext_dir, study.study_id)),
            recipe_current=recipe_is_current(previous, signature),
            force=bool(study_ids) or force_extract or protocol_forces(protocol, previous),
            reextract_outdated=reextract_outdated)
        if not should_extract:
            if reason == KEPT_OUTDATED:
                kept_outdated += 1
            else:
                up_to_date += 1
            continue
        entry = {"study_id": study.study_id, "pmid": study.identifiers.get("pmid"),
                 "title": (study.title or "")[:100], "reason": reason}
        checkpoint_root = store / "_audit" / "chunk-checkpoints" / study.study_id
        if namespace:
            checkpoint_root = checkpoint_root / namespace
        try:
            work = _chunk_work(extractor, checkpoint_root, study, text, scope)
        except (ChunkPlanError, ExtractorUnreachable, ValueError) as exc:
            cannot_chunk.append({**entry, "error": str(exc)})
            continue
        afresh = bool(study_ids) and not redo_started(checkpoint_root)
        if afresh:
            work = [{**chunk, "cached": False} for chunk in work]
        to_call = [int(c["chars"]) for c in work if not c["cached"]]
        describe_card = getattr(extractor, "context_work", None)
        card = describe_card(text, study.title) if callable(describe_card) else None
        if card and (afresh or not card["cached"]) and work:
            context_chars.append(int(card["chars"]))
        chunk_chars.extend(to_call)
        chunk_chars_all.extend(int(c["chars"]) for c in work)
        checks.append(check_work(study))
        would_extract.append({**entry, "chunks": len(work),
                              "chunks_cached": len(work) - len(to_call)})

    return {
        "dry_run": True,
        "studies": studies,
        "would_extract": would_extract,
        "up_to_date": up_to_date,
        "kept_outdated": kept_outdated,
        "no_local_fulltext": no_local_fulltext,
        "cannot_chunk": cannot_chunk,
        "chunk_chars": chunk_chars,
        "chunk_chars_all": chunk_chars_all,
        "context_chars": context_chars,
        "checks": checks,
        "judge_mode": getattr(extractor, "judge_mode", "rewrite"),
        "study_context": bool(getattr(extractor, "study_context", False)),
    }


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def with_estimate(plan: Mapping[str, Any], models: Mapping[str, str], prices: PriceTable,
                  *, verify: bool = True, check_model: str | None = None) -> dict[str, Any]:
    """Add planned model calls, estimated cost and a plain-words summary to a plan. With
    `check_model`, also those of the check of each study against its abstract."""
    # Extraction is paid only for chunks with no cached result; verification is
    # not cached, so it is paid for every chunk of every listed study.
    estimate = estimate_extraction(
        plan["chunk_chars"], models, prices, verify=verify,
        verify_chunk_chars=plan.get("chunk_chars_all", plan["chunk_chars"]),
        context_chars=plan.get("context_chars", ()),
        judge_mode=plan.get("judge_mode", "rewrite"),
        study_context=bool(plan.get("study_context", False)))
    report = {key: value for key, value in plan.items()
              if key not in ("chunk_chars", "chunk_chars_all", "context_chars", "checks")}
    if check_model and plan.get("checks"):
        check = estimate_check(plan["checks"], check_model, prices)
        estimate = {**estimate, "calls": {**estimate["calls"], "abstract_check": check["calls"]},
                    "expected_usd": round(estimate["expected_usd"] + check["expected"], 2),
                    "high_usd": round(estimate["high_usd"] + check["high"], 2),
                    "unpriced_models": sorted({*estimate["unpriced_models"], *check["unpriced_models"]})}
        models = {**models, "abstract_check": check_model}
    report["chunks_to_send"] = len(plan["chunk_chars"])
    report["planned_calls"] = estimate["calls"]
    report["estimated_cost_usd"] = {"expected": estimate["expected_usd"],
                                    "high": estimate["high_usd"]}
    report["estimate_basis"] = estimate["basis"]
    report["models"] = dict(models)
    if estimate["unpriced_models"]:
        report["unpriced_models"] = estimate["unpriced_models"]

    n = len(plan["would_extract"])
    parts = []
    if n == 0:
        parts.append("No extraction calls would be made.")
    else:
        calls = sum(estimate["calls"].values())
        parts.append(
            f"{_plural(n, 'study', 'studies')} would be extracted "
            f"({_plural(len(plan['chunk_chars']), 'chunk')}, about {calls} model calls), "
            f"estimated ${estimate['expected_usd']:.2f} and up to ${estimate['high_usd']:.2f}.")
        if "abstract_check" in estimate["calls"]:
            parts.append("Each study is then checked against its abstract; the estimate includes that.")
    if estimate["unpriced_models"]:
        parts.append("No price is known for " + ", ".join(estimate["unpriced_models"]) +
                     ', so the estimate leaves those calls out; add them under "pricing" '
                     "in config.json.")
    if plan["kept_outdated"]:
        parts.append(
            f"{_plural(plan['kept_outdated'], 'study', 'studies')} extracted with an earlier "
            "version or recipe would be kept as they are; add --reextract-outdated to redo them.")
    if plan["no_local_fulltext"]:
        parts.append(
            f"{_plural(plan['no_local_fulltext'], 'study', 'studies')} "
            f"{'has' if plan['no_local_fulltext'] == 1 else 'have'} no full text on disk. "
            "A real run looks for it online and extracts any it finds; that is not in "
            "this estimate.")
    if plan["cannot_chunk"]:
        parts.append(f"{_plural(len(plan['cannot_chunk']), 'study', 'studies')} could not be "
                     "split into chunks and would fail.")
    report["summary"] = " ".join(parts)
    return report
