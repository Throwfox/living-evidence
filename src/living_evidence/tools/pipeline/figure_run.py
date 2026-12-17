"""The figure-reading step: copy the numbers printed in a paper's figures and
image-only tables into text the extract step can read.

For every study whose stored full text is PMC XML: list the images the XML names,
fetch them from the public PMC bucket (open or text-mining licence only), have two
models copy each image, keep what both copied, and save the result beside the full
text. `extract` then reads that text after the paper's own (see
`tools/extract/figure_text.py`). Run this step before `extract`: text added later
changes the paper, so a study already extracted is extracted again.

PDF full texts are not read here.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from living_evidence.agent.figure_reader import READ_VERSION, FigureReader, agree, render
from living_evidence.tools.cost.prices import PriceTable, price_table, token_cost
from living_evidence.tools.extract.figure_text import HEADING, figures_dir, load_readings, readings_path
from living_evidence.tools.pipeline.extract_run import local_fulltext_path
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.sources import doi_oa, pmc_figures

DEFAULT_MODEL_A = "google/gemini-3-flash-preview"
DEFAULT_MODEL_B = "anthropic/claude-sonnet-4.6"
# For the dry-run estimate only: (prompt, completion) tokens a reading, measured on
# nine images in December 2026. The real cost is metered.
_TOKENS_A, _TOKENS_B = (1500, 900), (850, 750)
_HIGH_FACTOR = 1.5


def figure_models(cfg: dict[str, Any]) -> dict[str, str]:
    section = cfg.get("figures") if isinstance(cfg.get("figures"), dict) else {}
    return {"model_a": section.get("reader_a_model") or DEFAULT_MODEL_A,
            "model_b": section.get("reader_b_model") or DEFAULT_MODEL_B}


def _xml_studies(store: Path):
    """(study id, full-text path or None, why it is skipped) for every study."""
    fulltext_dir = store / "fulltext"
    for node in sorted((store / "studies").glob("s_*.json")):
        try:
            study = read_node(node)
        except Exception:                       # an unreadable study is the extract step's to report
            continue
        path = local_fulltext_path(fulltext_dir, study.study_id, study=study)
        if path is None:
            yield study.study_id, None, "no local full text"
        elif path.suffix.lower() != ".xml":
            yield study.study_id, None, f"full text is {path.suffix.lower().lstrip('.') or 'not XML'}"
        else:
            yield study.study_id, path, ""


def _usable(reading: Any, model: str) -> bool:
    return (isinstance(reading, dict) and reading.get("model") == model and not reading.get("error")
            and reading.get("prompt_version") == READ_VERSION and isinstance(reading.get("answer"), dict))


def _saved_item(saved: dict | None, href: str) -> dict:
    for item in (saved or {}).get("items") or []:
        if isinstance(item, dict) and item.get("href") == href:
            return item
    return {}


def plan_figures(store_dir: str | Path, models: dict[str, str], *,
                 prices: PriceTable | None = None) -> dict[str, Any]:
    """Dry run: how many images would be read and roughly what it costs. Reads the
    stored XML only; no network, no model."""
    prices = price_table(None) if prices is None else prices
    store = Path(store_dir)
    skipped: Counter[str] = Counter()
    images = already = xml = 0
    for _sid, path, why in _xml_studies(store):
        if path is None:
            skipped[why] += 1
            continue
        xml += 1
        raw = path.read_bytes()
        try:
            listed = pmc_figures.jats_images(raw)["images"]
        except Exception:
            skipped["XML could not be parsed"] += 1
            continue
        saved = load_readings(path, raw)
        for image in listed:
            images += 1
            readings = _saved_item(saved, image["href"]).get("readings") or {}
            already += _usable(readings.get("a"), models["model_a"]) and _usable(readings.get("b"), models["model_b"])
    todo = images - already
    expected, unpriced = 0.0, set()
    for model, tokens in ((models["model_a"], _TOKENS_A), (models["model_b"], _TOKENS_B)):
        cost = token_cost(model, tokens[0] * todo, tokens[1] * todo, prices)
        if cost is None:
            unpriced.add(model)
        else:
            expected += cost
    report: dict[str, Any] = {
        "dry_run": True, "studies_with_xml": xml, "studies_skipped": dict(skipped), "images": images,
        "already_read": already, "planned_calls": 2 * todo, "models": models,
        "estimated_cost_usd": {"expected": round(expected, 4), "high": round(expected * _HIGH_FACTOR, 4)},
        "note": "images are counted from the stored XML; licence and availability are checked in the real run"}
    if unpriced:
        report["unpriced_models"] = sorted(unpriced)
    return report


def run_figures(store_dir: str | Path, reader: FigureReader, *,
                fetch: Callable[[str], bytes] = doi_oa._default_fetch,
                on_progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    store = Path(store_dir)
    recipe = reader.recipe()
    totals: Counter[str] = Counter()
    skipped: Counter[str] = Counter()
    per_study: list[dict[str, Any]] = []
    for sid, path, why in _xml_studies(store):
        if path is None:
            skipped[why] += 1
            continue
        raw = path.read_bytes()
        try:
            listing = pmc_figures.jats_images(raw)
        except Exception as exc:
            skipped["XML could not be parsed"] += 1
            per_study.append({"study_id": sid, "status": f"XML could not be parsed: {exc}"[:160]})
            continue
        if not listing["images"]:
            skipped["no figure or image table in the XML"] += 1
            continue
        version = pmc_figures.open_version(listing["pmcid"], listing["version_id"], fetch=fetch)
        if not version["allowed"]:
            skipped[version["reason"]] += 1
            per_study.append({"study_id": sid, "status": version["reason"], "images": len(listing["images"])})
            continue
        saved = load_readings(path, raw)
        image_dir = figures_dir(path) / "images"
        image_dir.mkdir(parents=True, exist_ok=True)
        items, blocks = [], []
        for number, image in enumerate(listing["images"], 1):
            if on_progress is not None:
                on_progress({"study_id": sid, "i": number, "n": len(listing["images"]), "item": image["label"]})
            old = _saved_item(saved, image["href"])
            item: dict[str, Any] = {**image, "readings": {}, "rows": [], "disputed": []}
            try:
                data, name, media_type = pmc_figures.fetch_image(version["version_id"], image["href"], fetch=fetch)
            except Exception as exc:
                item.update(status="image_not_found", error=f"{type(exc).__name__}: {exc}"[:200])
                items.append(item)
                totals["image_not_found"] += 1
                continue
            digest = hashlib.sha256(data).hexdigest()
            (image_dir / name).write_bytes(data)
            item.update(image_file=name, image_sha256=digest)
            same_image = old.get("image_sha256") == digest
            for slot, model in (("a", reader.model_a), ("b", reader.model_b)):
                kept = (old.get("readings") or {}).get(slot) if same_image else None
                if _usable(kept, model):
                    item["readings"][slot] = kept
                    totals["readings_reused"] += 1
                else:
                    reading = reader.read(model, image["label"], image["caption"], data, media_type)
                    reading["prompt_version"] = READ_VERSION
                    item["readings"][slot] = reading
                    totals["readings_made"] += 1
            a, b = item["readings"]["a"], item["readings"]["b"]
            if a.get("error") or b.get("error"):
                item["status"] = "reader_failed"
            else:
                result = agree(a["answer"], b["answer"])
                item.update(status=result["status"], rows=result["rows"], disputed=result["disputed"])
                # A flow chart or design diagram holds cohort sizes and dates, which the
                # methods text already gives; it is kept in the record, not in the text.
                if result["rows"] and a["answer"].get("kind") == b["answer"].get("kind") == "diagram":
                    item["status"] = "diagram"
                block = "" if item["status"] == "diagram" else render(
                    image["label"], image["caption"], result["rows"])
                if block:
                    blocks.append(block)
            totals[item["status"]] += 1
            if item["status"] == "read":
                totals["rows_kept"] += len(item["rows"])
                totals["rows_or_cells_disputed"] += len(item["disputed"])
            items.append(item)
        text = "\n\n".join([HEADING, *blocks]) if blocks else ""
        record = {"schema_version": 1, "study_id": sid, "source_file": path.name,
                  "source_sha256": hashlib.sha256(raw).hexdigest(), "pmc_version": version["version_id"],
                  "license": version["license"], "reader": recipe, "items": items, "text": text,
                  "updated_at_epoch": time.time()}
        target = readings_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8")
        temporary.replace(target)
        totals["studies_read"] += 1
        totals["studies_with_text_added"] += bool(text)
        per_study.append({"study_id": sid, "status": "read", "images": len(items),
                          "by_status": dict(Counter(i["status"] for i in items)),
                          "rows_kept": sum(len(i["rows"]) for i in items if i["status"] == "read"),
                          "disputed": sum(len(i["disputed"]) for i in items if i["status"] == "read"),
                          "characters_added": len(text)})
    return {"reader": recipe, **{k: totals[k] for k in (
        "studies_read", "studies_with_text_added", "readings_made", "readings_reused", "read",
        "no_printed_numbers", "diagram", "readers_disagree", "reader_failed", "image_not_found", "rows_kept",
        "rows_or_cells_disputed")}, "studies_skipped": dict(skipped), "studies": per_study}


def figures_step(store_dir: str | Path, cfg: dict[str, Any], *, dry_run: bool = False,
                 on_progress=None) -> dict[str, Any]:
    models = figure_models(cfg)
    if dry_run:
        return plan_figures(store_dir, models, prices=price_table(cfg))
    key = cfg.get("openrouter_api_key")
    if not key:
        raise ValueError("openrouter_api_key not set; reading figures needs a model")
    return run_figures(store_dir, FigureReader(key, **models), on_progress=on_progress)
