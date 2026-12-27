"""The supplied logo files are used unchanged: packaged copies are the same bytes."""
import base64
import re
from pathlib import Path

from living_evidence.tools.dashboard.build import build_dashboard
from living_evidence.tools.logo import LOGO_DIR

ROOT = Path(__file__).parents[1]
SUPPLIED = ROOT / "assets" / "logo"
USED = {"logo-mark.svg", "logo-wordmark.svg", "favicon.svg", "favicon.ico", "apple-touch-icon.png"}


def test_the_packaged_files_are_the_supplied_ones():
    assert {path.name for path in LOGO_DIR.iterdir() if path.is_file()} == USED
    for name in USED:
        assert (LOGO_DIR / name).read_bytes() == (SUPPLIED / name).read_bytes(), name


def test_an_installed_copy_carries_the_logo_files():
    import tomllib
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["setuptools"]["package-data"]
    assert f"{LOGO_DIR.name}/*" in data["living_evidence.tools"]


def _embedded(page: str, before: str) -> bytes:
    return base64.b64decode(re.search(before + r'[^>]*data:image/svg\+xml;base64,([^"]+)"', page)[1])


def test_the_dashboard_header_shows_the_wordmark_from_inside_the_file(tmp_path):
    store = tmp_path / "__LOGO_WORDMARK__"             # a store's own text is never replaced
    store.mkdir()
    page = Path(build_dashboard(store)["path"]).read_text(encoding="utf-8")
    header = page.split("<header>")[1].split("</header>")[0]
    assert _embedded(header, "<img") == (SUPPLIED / "logo-wordmark.svg").read_bytes()
    assert 'alt="Living Evidence Synthesis"' in header and "Evidence Dashboard" in header
    assert _embedded(page, '<link rel="icon"') == (SUPPLIED / "favicon.svg").read_bytes()
    assert '"store": "__LOGO_WORDMARK__"' in page


def test_the_readme_opens_with_the_light_and_dark_wordmarks():
    top = (ROOT / "README.md").read_text(encoding="utf-8")[:600]
    assert top.startswith("<picture>")
    for name in ("logo-wordmark-dark.svg", "logo-wordmark.svg"):
        assert f"assets/logo/{name}" in top and (SUPPLIED / name).is_file()
