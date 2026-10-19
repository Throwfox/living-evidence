"""Fill the committed static template with prefill data -> protocol-<slug>.html.

NO model involvement: serialize prefill data (an existing Protocol, if any) and
the confirmed mode/resource_paths, splice into the __DATA__ token. The template
owns all layout/CSS/JS - this only injects data. Mirrors the same
generate-static-page-from-committed-template convention already used by
living_evidence's review-ui (src/living_evidence/tools/review/generate.py) and
dashboard (src/living_evidence/tools/dashboard/build.py): a CLI command
deterministically builds a self-contained HTML file (inline CSS/JS, no
network, no server); the user fills it in, then exports a JSON file and hands
it back - there is no live server involved.
"""
from __future__ import annotations

import dataclasses
import html
import json
from pathlib import Path

from lit_search.protocol import (
    CRITERIA_CATEGORIES, DATA_SOURCE_TYPES, KEYWORD_COMPONENTS, STUDY_DESIGNS,
    Protocol, default_year_period,
)

_TEMPLATE = Path(__file__).with_name("protocol_ui_template.html")
_SHELL_TEMPLATE = Path(__file__).with_name("search_shell_template.html")


def generate_protocol_html(
    output_dir: str | Path,
    slug: str,
    *,
    mode: str = "standalone",
    prefill: Protocol | dict | None = None,
    resource_paths: list[str] | None = None,
    narrow: dict | None = None,
    term_expansion: dict | None = None,
    scope_baseline: list | None = None,
) -> Path:
    """Render protocol-<slug>.html into output_dir and return its path.

    `prefill` seeds the form (e.g. when regenerating for a resumed run);
    omit it to start from a blank form with today's default 5-year window.
    `narrow` is a narrow_picos()-shaped AI-narrow result (options + clarifying
    questions) to render as a suggestions panel; omit for no panel.
    `term_expansion` is a draft_queries()-shaped result the query-draft
    builder uses instead of raw comma-split field text; omit to keep the
    builder's plain deterministic behavior.
    `scope_baseline` is the research question + PICO (the form's own
    scopeSnapshot() order) the criteria and query drafts were drafted from;
    when the current fields differ and dependent drafts exist, the form asks
    whether to regenerate them. Omit it to use the prefill itself as the
    baseline (no prompt until the user edits the scope).
    """
    if isinstance(prefill, Protocol):
        prefill_data = dataclasses.asdict(prefill)
    else:
        prefill_data = prefill

    data = {
        "slug": slug,
        "mode": mode,
        "default_year_period": default_year_period(),
        "resource_paths": resource_paths or [],
        "prefill": prefill_data,
        "narrow": narrow,
        "term_expansion": term_expansion,
        "scope_baseline": scope_baseline,
        # vocabularies the form renders its multi-selects and grouped criteria
        # editor from, so lit_search.protocol stays the single source of truth
        "study_designs": STUDY_DESIGNS,
        "data_source_types": DATA_SOURCE_TYPES,
        "criteria_categories": CRITERIA_CATEGORIES,
        "keyword_components": KEYWORD_COMPONENTS,
    }
    payload = json.dumps(data, ensure_ascii=False)
    payload = payload.replace("</", "<\\/")  # never let injected data close the script tag early
    rendered = _TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", payload)

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"protocol-{slug}.html"
    out.write_text(rendered, encoding="utf-8")
    return out


def generate_search_shell_html(
    output_dir: str | Path,
    slug: str,
    *,
    brand: str = "Living Evidence",
    iframe_src: str | None = None,
) -> Path:
    """Render search-<slug>.html: a small branded shell whose only content is an
    <iframe> embedding protocol-<slug>.html (or `iframe_src`, if a caller's own
    protocol page lives somewhere else). This is how a host project (e.g.
    living-evidence) surfaces literature-search's form as part of its own web
    experience without literature-search knowing anything about that host -
    the shell just points an iframe at the sibling file already written by
    `generate_protocol_html` into the same output_dir.
    """
    iframe_src = iframe_src or f"protocol-{slug}.html"
    rendered = (
        _SHELL_TEMPLATE.read_text(encoding="utf-8")
        .replace("__BRAND__", html.escape(brand))
        .replace("__SRC__", html.escape(iframe_src, quote=True))
    )

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"search-{slug}.html"
    out.write_text(rendered, encoding="utf-8")
    return out
