"""The texts people read, checked for stock wording (scripts/check_wording.py)."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "check_wording.py"
_spec = importlib.util.spec_from_file_location("check_wording", SCRIPT)
wording = importlib.util.module_from_spec(_spec)
sys.modules["check_wording"] = wording
_spec.loader.exec_module(wording)


def test_nothing_people_read_sounds_like_a_machine():
    """A new hit fails here, with its file and line. Reword it; add a term to
    scripts/wording_allowed.json only when it is the right word, with the reason."""
    used = set()
    hits = wording.check(used=used)
    assert not hits, "\n" + "\n".join(map(str, hits))
    stale = set(wording.allowed()) - used
    assert not stale, f"no text needs these allowed terms any more: {stale}"
    assert all(len(why) > 10 for why in wording.allowed().values())


def test_every_kind_of_text_is_read():
    """The list of places must keep finding the pages when files move."""
    found = {p.relative_to(wording.ROOT).as_posix() for pattern in wording.READ for p in wording.ROOT.glob(pattern)}
    for pattern in wording.READ:
        assert list(wording.ROOT.glob(pattern)), pattern
    site, app = "src/living_evidence/tools/dashboard/site/", "src/living_evidence/webapp/"
    assert {site + "templates/about.html", site + "templates/question.html", site + "assets/app.js", site + "tour.json", app + "templates/base.html",
            app + "templates/pipeline/step.html", app + "templates/protocol/review.html", app + "routes/pipeline.py", "README.md"} <= found
    said = " ".join(text for _, text in wording.texts(wording.ROOT / site / "templates" / "about.html"))
    assert "Results are read from the" in said and "Two language models read each paper" in said
    assert "Read how to set it up" in " ".join(t for _, t in wording.texts(wording.ROOT / app / "templates" / "base.html"))


CASES = {
    "page.html": ('''<p>Fine text.</p>
<style>.a::before{content:"a — b"}</style>
{# a note — for us #}<td>—</td><td>{{ x or "—" }}</td>
<p title="A seamless view">Ok</p>
<p>{{ a }} — {{ b }}</p><b>—{{ chip }}</b>
{{ card(said, "We delve into it") }}
<p>It is not only fast
but also cheap.</p>
<script>
// a note — for us
show("Nothing here — yet"); x = /—/; y = "—";
</script>
''', [(4, "stock word"), (5, "dash that joins clauses"), (6, "stock word"), (7, "not only ... but also"), (11, "dash that joins clauses")]),
    "code.py": ('''"""A note — for us, robust."""
def f(x):
    """Another — one."""
    a = "—"
    b = f"{x} — {a}"
    return "It is important to note " \\
           "this", "robust"
''', [(5, "dash that joins clauses"), (6, "stock phrase")]),
    "tour.json": ('''{"_note": "for us — here",
 "text": "Fine.",
 "other": "Overall, a comprehensive view"}
''', [(3, "stock phrase"), (3, "stock word")]),
    "app.js": ('''/* a robust — note */
var a = "Couldn’t load it — reload the page", b = "—", c = x ? 'Let’s dive in' : `${n} — ${m}`;
''', [(2, "dash that joins clauses"), (2, "dash that joins clauses"), (2, "stock phrase")]),
    "notes.md": ('''# Title
Run `a — b` or see [this](x—y.md).
```
a — b
```
| a | — |
A list — with a dash -- and another.
Whether you’re new or not.
''', [(7, "dash that joins clauses"), (7, "dash that joins clauses"), (8, "stock phrase")]),
}


@pytest.mark.parametrize("name", CASES)
def test_a_hit_names_its_file_and_line(tmp_path, name):
    source, expected = CASES[name]
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    assert sorted((h.line, h.rule) for h in wording.check([path])) == sorted(expected)


def test_real_contrasts_and_allowed_terms_pass():
    told = lambda text, terms=None: [rule for _, rule, _ in wording.problems(1, text, terms)]
    assert not told("They sort each estimate. They do not decide which studies answer the question.")
    assert not told("Below 1, the outcome was less frequent; 20–25 °C, pp. 12–18, −1.72")
    assert told("a robust variance estimator") == ["stock word"]
    assert not told("a robust variance estimator", {"robust variance": "the name of a method"})
    assert told("a robust variance estimator, robust to doubt", {"robust variance": "the name of a method"}) == ["stock word"]


def test_the_script_prints_the_place_and_fails(tmp_path):
    bad, good = tmp_path / "bad.md", tmp_path / "good.md"
    bad.write_text("Fine.\n\nA seamless tool.\n")
    good.write_text("Fine.\n")
    run = lambda path: subprocess.run([sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True, timeout=30)
    failed, passed = run(bad), run(good)
    assert failed.returncode == 1 and "bad.md:3: stock word: A seamless tool." in failed.stdout
    assert passed.returncode == 0 and "Nothing to reword" in passed.stdout


def test_the_allowed_terms_are_a_list_with_reasons():
    assert set(json.loads(wording.ALLOWED.read_text(encoding="utf-8"))) == {"_note", "terms"}
