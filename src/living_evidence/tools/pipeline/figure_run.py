"""The figure-reading step: copy the numbers printed in a paper's figures and
image-only tables into text the extract step can read.

For a study whose stored full text is PMC XML: list the images the XML names and
fetch them from the public PMC bucket (open or text-mining licence only). For a
study whose full text is a PDF, or the text of a PDF a user uploaded: find the
pictures inside the PDF (figures held as raster images; their numbers are not in
the PDF's text) and render them. Either
way two models copy each image, what both copied is kept, and the result is saved
beside the full text. `extract` then reads that text after the paper's own (see
`tools/extract/figure_text.py`). Run this step before `extract`: text added later
changes the paper, so a study already extracted is extracted again.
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
from living_evidence.tools.model_servers import key_needed, model_access
from living_evidence.tools.extract.figure_text import HEADING, figures_dir, load_readings, readings_path
from living_evidence.tools.pipeline.extract_run import local_fulltext_path, uploaded_pdf_path
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.sources import doi_oa, pdf_figures, pmc_figures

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


def _fulltext_studies(store: Path):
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
        elif _pictures_file(store, study.study_id, path) is None:
            yield study.study_id, None, f"full text is {path.suffix.lower().lstrip('.') or 'of an unknown kind'}"
        else:
            yield study.study_id, path, ""


def _pictures_file(store: Path, study_id: str, path: Path) -> Path | None:
    """The file a study's pictures come from: its XML or PDF full text itself, or
    the PDF a user uploaded when the full text is the text made from it."""
    if path.suffix.lower() in (".xml", ".pdf"):
        return path
    return uploaded_pdf_path(store / "fulltext", study_id, path)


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
    images = already = xml = pdf = uploaded = 0
    for sid, path, why in _fulltext_studies(store):
        if path is None:
            skipped[why] += 1
            continue
        raw = path.read_bytes()
        pictures = _pictures_file(store, sid, path) or path
        is_pdf = pictures.suffix.lower() == ".pdf"
        try:
            pictures_raw = raw if pictures == path else pictures.read_bytes()
            listed = (pdf_figures.pdf_images(pictures_raw, render=False) if is_pdf
                      else pmc_figures.jats_images(pictures_raw)["images"])
        except Exception:
            skipped["PDF could not be read" if is_pdf else "XML could not be parsed"] += 1
            continue
        pdf += is_pdf
        xml += not is_pdf
        uploaded += pictures != path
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
        "dry_run": True, "studies_with_xml": xml, "studies_with_pdf": pdf,
        "studies_with_uploaded_pdf": uploaded,
        "studies_skipped": dict(skipped), "images": images,
        "already_read": already, "planned_calls": 2 * todo, "models": models,
        "estimated_cost_usd": {"expected": round(expected, 4), "high": round(expected * _HIGH_FACTOR, 4)},
        "note": "images are counted from the stored files; for XML, licence and availability are checked in the real run"}
    if unpriced:
        report["unpriced_models"] = sorted(unpriced)
    return report


def _compare(item: dict[str, Any]) -> str:
    """Set an item's status, rows and disputed rows from its two readings, and return
    the text it adds to the paper ("" for none)."""
    a, b = item["readings"]["a"], item["readings"]["b"]
    result = agree(a["answer"], b["answer"])
    item.update(status=result["status"], rows=result["rows"], disputed=result["disputed"])
    # A flow chart or design diagram holds cohort sizes and dates, which the
    # methods text already gives; it is kept in the record, not in the text.
    if result["rows"] and a["answer"].get("kind") == b["answer"].get("kind") == "diagram":
        item["status"] = "diagram"
    return "" if item["status"] == "diagram" else render(item["label"], item["caption"], result["rows"])


def _write_readings(target: Path, record: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8")
    temporary.replace(target)


def recompare_figures(store_dir: str | Path, *, study_ids: list[str] | None = None,
                      dry_run: bool = False) -> dict[str, Any]:
    """Compare the saved readings again with the current rules. No image is fetched
    and no model is called. A study whose text changes is extracted again by the next
    `extract`; `dry_run` lists those studies and writes nothing."""
    changed: list[dict[str, Any]] = []
    for sid, path, _why in _fulltext_studies(Path(store_dir)):
        if path is None or (study_ids is not None and sid not in study_ids):
            continue
        record = load_readings(path, path.read_bytes())
        if not record:
            continue
        before, blocks = {}, []
        for item in record.get("items") or []:
            before[item.get("href")] = 0 if item.get("status") == "diagram" else len(item.get("rows") or [])
            readings = item.get("readings") or {}
            if all(isinstance((readings.get(slot) or {}).get("answer"), dict) for slot in ("a", "b")):
                block = _compare(item)
                if block:
                    blocks.append(block)
        text = "\n\n".join([HEADING, *blocks]) if blocks else ""
        if text == (record.get("text") or ""):
            continue
        figures = [{"label": item["label"],
                    "rows_added": (0 if item["status"] == "diagram" else len(item["rows"])) - before[item["href"]]}
                   for item in record["items"] if "rows" in item]
        changed.append({"study_id": sid, "rows_added": sum(f["rows_added"] for f in figures),
                        "figures": [f for f in figures if f["rows_added"]],
                        "characters_added": len(text) - len(record.get("text") or "")})
        if not dry_run:
            record.update(text=text, updated_at_epoch=time.time())
            _write_readings(readings_path(path), record)
    return {"dry_run": dry_run, "studies_changed": len(changed),
            "rows_added": sum(entry["rows_added"] for entry in changed), "studies": changed}


def run_figures(store_dir: str | Path, reader: FigureReader, *,
                fetch: Callable[[str], bytes] = doi_oa._default_fetch,
                on_progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    store = Path(store_dir)
    recipe = reader.recipe()
    totals: Counter[str] = Counter()
    skipped: Counter[str] = Counter()
    per_study: list[dict[str, Any]] = []
    for sid, path, why in _fulltext_studies(store):
        if path is None:
            skipped[why] += 1
            continue
        raw = path.read_bytes()
        pictures = _pictures_file(store, sid, path) or path
        is_pdf = pictures.suffix.lower() == ".pdf"
        try:
            pictures_raw = raw if pictures == path else pictures.read_bytes()
            listing = ({"images": pdf_figures.pdf_images(pictures_raw)} if is_pdf
                       else pmc_figures.jats_images(pictures_raw))
        except Exception as exc:
            reason = "PDF could not be read" if is_pdf else "XML could not be parsed"
            skipped[reason] += 1
            per_study.append({"study_id": sid, "status": f"{reason}: {exc}"[:160]})
            continue
        if not listing["images"]:
            skipped["no figure picture in the PDF" if is_pdf
                    else "no figure or image table in the XML"] += 1
            continue
        if is_pdf:
            # The pictures are in the stored file itself: nothing is fetched.
            version = {"allowed": True, "version_id": None, "license": None}
        else:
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
            item: dict[str, Any] = {**{k: v for k, v in image.items() if k not in ("image", "media_type")},
                                    "readings": {}, "rows": [], "disputed": []}
            try:
                if is_pdf:
                    data, name, media_type = image["image"], f"{image['href']}.png", image["media_type"]
                else:
                    data, name, media_type = pmc_figures.fetch_image(
                        version["version_id"], image["href"], fetch=fetch)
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
                block = _compare(item)
                if block:
                    blocks.append(block)
            totals[item["status"]] += 1
            if item["status"] == "read":
                totals["rows_kept"] += len(item["rows"])
                totals["rows_or_cells_disputed"] += len(item["disputed"])
            items.append(item)
        text = "\n\n".join([HEADING, *blocks]) if blocks else ""
        record = {"schema_version": 1, "study_id": sid, "source_file": path.name,
                  "source_sha256": hashlib.sha256(raw).hexdigest(),
                  "source_kind": "pdf" if is_pdf else "xml", "pmc_version": version["version_id"],
                  "license": version["license"], "reader": recipe, "items": items, "text": text,
                  "updated_at_epoch": time.time()}
        if pictures != path:
            # The readings belong to the text (source_file); the pictures came from
            # the uploaded PDF that text was made from.
            record.update(pictures_file=pictures.name,
                          pictures_sha256=hashlib.sha256(pictures_raw).hexdigest())
        _write_readings(readings_path(path), record)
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
    access = model_access(cfg, models.values())
    if access is None:
        raise ValueError(key_needed(cfg, "reading figures", models.values()))
    return run_figures(store_dir, FigureReader(access, **models), on_progress=on_progress)
