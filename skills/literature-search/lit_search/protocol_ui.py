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
import json
from pathlib import Path

from lit_search.protocol import Protocol, default_year_period

_TEMPLATE = Path(__file__).with_name("protocol_ui_template.html")


def generate_protocol_html(
    output_dir: str | Path,
    slug: str,
    *,
    mode: str = "standalone",
    prefill: Protocol | dict | None = None,
    resource_paths: list[str] | None = None,
) -> Path:
    """Render protocol-<slug>.html into output_dir and return its path.

    `prefill` seeds the form (e.g. when regenerating for a resumed run);
    omit it to start from a blank form with today's default 5-year window.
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
    }
    payload = json.dumps(data, ensure_ascii=False)
    payload = payload.replace("</", "<\\/")  # never let injected data close the script tag early
    html = _TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", payload)

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"protocol-{slug}.html"
    out.write_text(html, encoding="utf-8")
    return out
