"""What each step page shows of the results already saved in a project. Nothing here
runs a step or calls a model."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

from living_evidence.webapp.answers import answer

PER_PAGE = 25


def _number(value: str | None) -> int:
    return int(value) if value and value.isdigit() else 1


def linker(slug: str, key: str, query) -> Callable[..., str]:
    """Links back to this page that keep the reader's other choices."""
    current = {k: v for k, v in query.items() if k not in ("notice", "estimate", "query", "view")}

    def link(anchor: str, **changes) -> str:
        chosen = {k: v for k, v in {**current, **changes}.items() if v not in (None, "")}
        return f"/store/{slug}/step/{key}" + (f"?{urlencode(chosen)}" if chosen else "") + f"#{anchor}"
    return link


def listed(rows: list, filters: list[tuple[str, str, Callable]], query, name: str, page_name: str) -> dict[str, Any]:
    """One page of the rows a filter keeps, with every filter's count."""
    show = query.get(name)
    keep = next((test for key, _, test in filters if key == show), None)
    if keep is None:
        show, keep = filters[0][0], filters[0][2]
    kept = [row for row in rows if keep(row)]
    pages = max(1, -(-len(kept) // PER_PAGE))
    page = min(max(_number(query.get(page_name)), 1), pages)
    return {"rows": kept[(page - 1) * PER_PAGE:page * PER_PAGE], "total": len(kept), "show": show,
            "filters": [(key, text, sum(map(test, rows))) for key, text, test in filters],
            "page": page, "pages": pages, "name": name, "page_name": page_name}


def _everything(_row) -> bool:
    return True


# --- the Simple view's summary ---------------------------------------------------------------

def summary(store: Path, key: str, cfg: dict, cfg_path: Path) -> dict[str, Any] | None:
    """One step in short (tools/step_summary.py), from the same remembered answers as the lists."""
    from living_evidence.agent.term_readings import term_effects_and_readings
    from living_evidence.tools.step_summary import step_summary
    from living_evidence.webapp import pipeline

    def work():
        more = term_effects_and_readings(store, cfg, cfg_path) if key == "code" else {}
        return step_summary(store, key, get=lambda name: _result(store, name), **more)
    return answer(store, f"summary:{key}", work, audit=True,
                  depends_on=pipeline._outside(store, cfg, cfg_path) if key == "code" else ())


def _result(store: Path, name: str) -> Any:
    """A step's saved results, remembered under the name the lists use."""
    from living_evidence.tools import step_summary as short
    from living_evidence.webapp import pipeline
    from living_evidence.webapp.routes.stages import _claim_inventory, _fulltext_inventory
    if name == "statuses":
        return pipeline.project_statuses(store)
    if name == "terms":
        return _all_terms(store)
    if name == "fulltext":
        return answer(store, name, lambda: _fulltext_inventory(store))
    if name == "extract results":
        from living_evidence.tools.extract.results import extract_results
        return answer(store, name, lambda: extract_results(store, _claim_inventory(store)[0]), audit=True)
    if name == "waiting for full text":
        from living_evidence.tools.extract.results import waiting_for_full_text
        return answer(store, name, lambda: waiting_for_full_text(store, _claim_inventory(store)[0]))
    if name == "estimates":
        from living_evidence.tools.synthesis.results import estimate_results
        return answer(store, name, lambda: estimate_results(store, _claim_inventory(store)[0]))
    return answer(store, name, lambda: short._load(store, name), audit=name == "screening")


# --- Find & screen ---------------------------------------------------------------------------

def find_view(store: Path, query) -> dict[str, Any]:
    from living_evidence.tools.find.results import flow, flow_svg, flow_text, screening_results
    from living_evidence.tools.review.screening import load_hand_counts
    found = answer(store, "screening", lambda: screening_results(store), audit=True)
    hand = load_hand_counts(store)
    if not found["records"] and not found["searches"] and not hand:
        return {"screening": None}
    stages = answer(store, "flow", lambda: flow(store, found), audit=True)
    records = listed(found["records"], [
        ("all", "All", _everything), ("included", "Included", lambda r: r["decision"] == "included"),
        ("excluded", "Excluded", lambda r: r["decision"] == "excluded"),
        ("queued", "Citation not verified", lambda r: r["decision"] == "citation not verified"),
        ("tiebreak", "Tiebreak", lambda r: r["tiebreak"]),
        ("manual", "Changed by hand", lambda r: bool(r["manual"]))], query, "records", "rp")
    return {"screening": {"searches": found["searches"][::-1], "list": records, "hand": hand,
                          "flow_text": flow_text(stages), "flow_svg": flow_svg(stages)}}


# --- Extract ---------------------------------------------------------------------------------

def extract_view(store: Path, query, spent: float | None) -> dict[str, Any]:
    from living_evidence.tools.extract.results import extract_results
    from living_evidence.webapp.routes.stages import _claim_inventory
    found = answer(store, "extract results",
                   lambda: extract_results(store, _claim_inventory(store)[0]), audit=True)
    if not found["studies"] or not (found["totals"]["findings"] or found["totals"]["cost_here"]):
        return {"extracted": None}
    studies = listed(found["studies"], [
        ("all", "All", _everything), ("disagree", "One result, two values", lambda s: s["disagree"] > 0),
        ("to_check", "Another number to check", lambda s: s["to_check"] > 0),
        ("rounding", "Rounding only", lambda s: s["rounding"] > 0),
        ("no_fulltext", "No full text", lambda s: not s["fulltext"]),
        ("no_place", "Place not recorded", lambda s: s["no_place"] > 0),
        ("no_findings", "Read, no findings", lambda s: not s["findings"] and s["state"] == "read"),
        ("to_extract", "To extract", lambda s: s["state"] == "to_extract"),
        ("by_hand", "Added by hand", lambda s: s["by_hand"] > 0),
        ("again", "Extracted more than once", lambda s: len(s["runs"]) > 1)], query, "studies", "sp")
    return {"extracted": {"totals": found["totals"], "list": studies, "spent": spent}}


# --- Standardize terms -----------------------------------------------------------------------

def _all_terms(store: Path) -> dict:
    from living_evidence.tools.synthesis.results import term_results
    from living_evidence.webapp.routes.stages import _claim_inventory
    return answer(store, "terms", lambda: term_results(store, _claim_inventory(store)[0]))


def _vocabulary(cfg: dict, cfg_path: Path):
    from living_evidence.tools.schema.steps import StepError, open_vocabulary
    try:
        return open_vocabulary(cfg, cfg_path)
    except (StepError, OSError):
        return None


def term_view(store: Path, query, cfg: dict, cfg_path: Path) -> dict[str, Any]:
    found = _all_terms(store)
    if not found["terms"]:
        return {"terms": None}
    words, facet = (query.get("q") or "").strip(), query.get("facet") or ""
    rows = [r for r in found["terms"] if words.lower() in r["label"].lower() and facet in ("", r["facet"])]
    page = listed(rows, [
        ("all", "All", _everything), ("look", "Needs a look", lambda r: r["needs_look"]),
        ("coded", "Coded", lambda r: r["coded"]), ("uncoded", "Not coded", lambda r: not r["coded"]),
        ("rule", "By rule", lambda r: r["how"] == "rule"),
        ("disagreed", "Models disagreed", lambda r: r["how"] == "disagreed")], query, "terms", "tp")
    vocabulary = _vocabulary(cfg, cfg_path)
    concepts = {}
    if vocabulary is not None:
        concepts = {i: vocabulary.concept(i) for row in page["rows"] for i in row["concept_ids"]}
    return {"terms": {"list": page, "counts": found["counts"], "without_codes": found["without_codes"],
                      "concepts": concepts, "has_vocabulary": vocabulary is not None, "q": words, "facet": facet}}


def find_term(store: Path, facet: str, label: str) -> dict | None:
    return next((r for r in _all_terms(store)["terms"] if (r["facet"], r["label"]) == (facet, label)), None)


def term_reading(store: Path, cfg_path: Path, row: dict) -> dict | None:
    """What the models said about one term; None without the vocabulary index."""
    from living_evidence.agent.saved_answers import term_answers
    from living_evidence.tools.config import load_config
    from living_evidence.tools.schema.steps import coding_topic
    models = {k: v or "" for k, v in row["models"].items() if k in ("model_a", "model_b", "judge_model")}
    vocabulary = _vocabulary(load_config(cfg_path) if cfg_path.is_file() else {}, cfg_path)
    if len(models) < 3 or vocabulary is None:
        return None
    return term_answers(store / "_audit" / "model-cache" / "standard-codes.jsonl", vocabulary,
                        models, coding_topic(store), row["facet"], row["label"])


# --- Classify estimates ----------------------------------------------------------------------

def estimate_view(store: Path, query) -> dict[str, Any]:
    if not any((store / "estimate_labels").glob("c_*.json")):
        return {"estimates": None}
    from living_evidence.agent.saved_answers import estimate_answers
    from living_evidence.tools.schema.mdio import read_node
    from living_evidence.tools.synthesis.labels import label_inputs
    from living_evidence.tools.synthesis.results import estimate_results
    from living_evidence.webapp.routes.stages import _claim_inventory
    found = answer(store, "estimates", lambda: estimate_results(store, _claim_inventory(store)[0]))
    words = (query.get("q") or "").strip()
    rows = [r for r in found["estimates"] if not words or words.lower() in " ".join(
        str(r[name] or "") for name in ("title", "pmid", "outcome", "population", "intervention", "comparator")).lower()]
    page = listed(rows, [
        ("all", "All", _everything), ("look", "Needs a look", lambda r: bool(r["needs_look"])),
        *((name, text, lambda r, name=name: r["analysis_type"] == name) for name, text in (
            ("main", "Main"), ("sensitivity", "Sensitivity"), ("subgroup", "Subgroup"), ("unclear", "Unclear"))),
        ("judged", "Third model decided", lambda r: r["agreement"] == "judged")], query, "estimates", "ep")
    answers = store / "_audit" / "model-cache" / "estimate-labels.jsonl"
    shown = []
    for row in page["rows"]:
        path = next((p for p in (store / d / f"{row['claim_id']}.json" for d in ("curated_claims", "claims"))
                     if p.is_file()), None)
        said = estimate_answers(answers, row["models"], label_inputs(read_node(path))) if path and row["models"] else []
        shown.append({**row, "answers": said})
    return {"estimates": {"list": {**page, "rows": shown}, "in_words": found["in_words"], "q": words}}
