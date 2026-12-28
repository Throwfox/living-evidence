"""The guided tours: one file of text, a marked element for every stop, and where the box goes."""
import json
import re
import shutil
import subprocess

import pytest

from living_evidence.tools.dashboard.model import build_model
from living_evidence.tools.dashboard.public import BANNED, export_site, public_model
from living_evidence.tools.dashboard.render import ASSETS, SITE, AppLinks, Pages, single_file, tour_data
from tests.dashboard_stores import questions_store

TEXT = json.loads((SITE / "tour.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return questions_store(tmp_path_factory.mktemp("tour"))


def _marked(page):
    return set(re.findall(r'data-tour="(\w+)"', page))


def _sentences(text):
    return [s for s in re.split(r"(?<=[.?!])\s+", text) if s]


@pytest.mark.parametrize("name", ["dashboard", "steps"])
def test_the_text_is_short_and_complete(name):
    tour = TEXT[name]
    assert 6 <= len(tour["stops"]) <= 8 and tour["button"] and tour["offer"]["title"] and tour["offer"]["text"]
    for stop in tour["stops"]:
        assert set(stop) == {"page", "at", "title", "text"}
        assert 1 <= len(_sentences(stop["text"])) <= 2 and len(stop["text"]) <= 180, stop["title"]
        assert not BANNED.search(stop["title"] + " " + stop["text"])
    assert set(TEXT["buttons"]) == {"next", "back", "close", "done", "start", "skip", "count"}


def test_the_dashboard_tour_covers_what_a_reader_has_to_know():
    said = " ".join(s["text"] for s in TEXT["dashboard"]["stops"])
    assert [s["at"] for s in TEXT["dashboard"]["stops"]] == ["search", "filters", "row", "open", "facts", "tabs", "study", "source"]
    assert "1 means no difference" in said and "left of 1 means a lower risk with {drug}" in said and "95% interval" in said


@pytest.mark.parametrize("mode", ["internal", "public"])
def test_every_stop_has_its_element_on_the_page(store, mode):
    model = build_model(store)
    model = public_model(model) if mode == "public" else model
    pages, links = Pages(model, mode), AppLinks("demo")
    question = next(q for q in model["questions"] if q["slug"].startswith("thyroid-cancer-glp-1-ras-vs-dpp-4"))
    drawn = {"index": pages.index(links), "question": pages.question(question, links)}
    for stop in TEXT["dashboard"]["stops"]:
        assert stop["at"] in _marked(drawn[stop["page"]]), stop["at"]
    template = drawn["index"][drawn["index"].index('<template id="row">'):]     # rows drawn by the script have them too
    assert {"row", "open"} <= _marked(template)
    for page in drawn.values():
        data = json.loads(re.search(r'id="le-tour">(.*?)</script>', page, re.S).group(1))
        assert data["button"] == "How to read" and "GLP-1 RA" in data["stops"][2]["text"] and "{drug}" not in json.dumps(data)
        assert re.search(r"<button[^>]*data-tour-start[^>]*hidden", page)            # shown by the script
    assert "le-tour" not in pages.about(links)


def test_the_labelled_row_is_the_one_shown(store):
    """The stop about labels points at a row that has one, when there is such a row."""
    model = build_model(store)
    question = next(q for q in model["questions"] if q["slug"].startswith("thyroid-cancer-glp-1-ras-vs-dpp-4"))
    page = Pages(model, "internal").question(question, AppLinks("demo"))
    rows = re.findall(r'<tr role="row" data-row.*?</tr>', page, re.S)
    marked = [row for row in rows if 'data-tour="study"' in row]
    assert 'class="label"' in marked[0] and 'data-picked="1"' in marked[0]
    assert len(marked) == page.count('role="tabpanel"')


def test_the_public_site_and_the_single_file_carry_the_tour(store, tmp_path):
    export_site(store, tmp_path / "site")
    for name in ("tour.js", "tour.css"):
        assert (tmp_path / "site" / "assets" / name).read_bytes() == (ASSETS / name).read_bytes()
    index = (tmp_path / "site" / "index.html").read_text()
    assert "assets/tour.js" in index and "assets/tour.css" in index
    page = single_file(build_model(store))
    assert "LETour" in page and ".tour-box" in page and 'src="' not in re.sub(r"<script.*?</script>", "", page, flags=re.S)


def test_the_script_asks_for_nothing_and_survives_without_storage():
    script = (ASSETS / "tour.js").read_text()
    assert not re.search(r"\bfetch\(|XMLHttpRequest|import\s|https?://", script)
    for use in re.finditer(r"localStorage", script):
        assert "try" in script[max(0, use.start() - 200):use.start()]
    assert "smooth" not in script and "prefers-reduced-motion" in (ASSETS / "tour.css").read_text()


def test_the_steps_tour_says_where_it_is():
    data = tour_data("steps", here="step/extract", base="/store/demo")
    assert data["here"] == "step/extract" and data["base"] == "/store/demo" and data["whole"]
    assert not tour_data("dashboard", drug="GLP-1 RA")["whole"]


# ---- where the box goes ----

@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_the_box_never_leaves_the_window_or_covers_what_it_explains():
    cases = """
      const t = globalThis.LETour, out = [];
      const over = (a, b) => a.left < b.left + b.width && b.left < a.left + a.width && a.top < b.top + b.height && b.top < a.top + a.height;
      const view = {width: 1440, height: 900}, size = {width: 340, height: 190};
      const at = (left, top, width, height, v, s) => { const h = {left, top, width, height}, b = t.layout(h, s || size, v || view); return {inside: b.left >= 0 && b.top >= 0 && b.left + (s || size).width <= (v || view).width && b.top + (s || size).height <= (v || view).height, over: over({...b, ...(s || size)}, h), side: b.side}; };
      out.push(at(300, 200, 800, 60), at(300, 800, 800, 60), at(928, 60, 360, 780), at(0, 0, 1440, 900), at(1300, 100, 130, 40));
      const phone = {width: 390, height: 844}, wide = {width: 366, height: 200};
      out.push(at(20, 100, 350, 120, phone, wide), at(20, 700, 350, 120, phone, wide), at(0, 0, 390, 844, phone, wide));
      console.log(JSON.stringify(out));
    """
    run = subprocess.run(["node", "-e", (ASSETS / "tour.js").read_text() + ";\n" + cases], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    found = json.loads(run.stdout)
    assert all(b["inside"] for b in found)
    assert [b["side"] for b in found[:3]] == ["below", "above", "left"]
    assert not any(b["over"] for b in (*found[:3], found[4], *found[5:7]))
