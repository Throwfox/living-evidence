"""The public website of a project: what it holds, what it must never hold, and the check
that refuses it. Everything here is written to a temporary folder; nothing goes online."""
import csv
import io
import json
import re

import pytest

from living_evidence.tools.dashboard.model import build_model
from living_evidence.tools.dashboard.public import (
    BANNED, MARK, STRETCH, ExportRefused, check, default_folder, export_site, public_model,
)
from tests.dashboard_stores import questions_store

KEY = "sk-or-v1-0123456789abcdef0123456789abcdef"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return questions_store(tmp_path_factory.mktemp("site"))


@pytest.fixture(scope="module")
def site(store, tmp_path_factory):
    folder = tmp_path_factory.mktemp("out") / "site"
    result = export_site(store, folder, config={"openrouter_api_key": KEY})
    return folder, result


def _rows(folder, name):
    return list(csv.DictReader(io.StringIO((folder / "data" / name).read_text(encoding="utf-8-sig"))))


# ---- what is written ----

def test_the_site_has_a_page_for_every_question_and_its_tables(store, site):
    folder, result = site
    model = build_model(store)
    assert result["privacy_check"] == "passed" and result["questions"] == len(model["questions"])
    for question in model["questions"]:
        assert question["title"] in (folder / "q" / question["slug"] / "index.html").read_text(encoding="utf-8")
    for name in ("index.html", "about/index.html", "data/index.html", "404.html", "_headers", "assets/styles.css",
                 "assets/app.js", "assets/plot.js", "assets/fonts/HankenGrotesk-Variable.woff2"):
        assert (folder / name).is_file(), name
    assert len(_rows(folder, "questions.csv")) == len(model["questions"])
    shown = [r for r in _rows(folder, "estimates.csv") if r["shown_for_study"] == "yes"]
    assert len(shown) == sum(row["picked"] for q in model["questions"] for row in q["rows"])
    main = next(r for r in shown if r["pmid"] == "1001" and r["ratio"] == "HR")
    assert (main["value"], main["low"], main["high"], main["people"], main["in_abstract"]) == ("0.8", "0.6", "0.95", "4600", "same value")


def test_every_link_and_file_a_page_asks_for_is_in_the_folder(site):
    """Relative links only, so it opens on any static host and in any folder."""
    folder, _ = site
    for page in folder.rglob("*.html"):
        text = page.read_text(encoding="utf-8")
        for address in re.findall(r'(?:href|src)="([^"]*)"', text):
            place = re.split(r"[?#]", address)[0]
            if not place or address.startswith(("https://pubmed.ncbi.nlm.nih.gov/", "https://doi.org/")):
                continue
            assert "://" not in address and not address.startswith("mailto:"), (page.name, address)
            target = folder / place.lstrip("/") if page.name == "404.html" else page.parent / place
            assert (target / "index.html").is_file() if place.endswith("/") else target.is_file(), (str(page), address)
    for name in ("app.js", "plot.js", "styles.css"):
        code = (folder / "assets" / name).read_text(encoding="utf-8")
        assert not re.search(r"https?://(?!www\.w3\.org/2000/svg|pubmed\.|doi\.org)", code), name


def test_nothing_of_the_local_app_or_the_project_is_published(store, site):
    folder, _ = site
    inside = "\n".join(p.read_text(encoding="utf-8") for p in folder.rglob("*") if p.suffix in (".html", ".csv", ".json"))
    for claim in (store / "claims").glob("*.json"):
        assert not re.search(rf"\b{claim.stem}\b", inside), claim.stem
    for word in ("Internal view", "Mark reviewed", "Flag on dashboard", "Extract again", "Check again", "rkv_", str(store), KEY,
                 "openrouter", "All findings"):
        assert word not in inside, word
    assert not BANNED.search(re.sub(r"<[^>]+>", " ", (folder / "about" / "index.html").read_text(encoding="utf-8")))


def test_passages_are_cut_around_their_number_and_can_be_left_out(store):
    model = build_model(store)
    names = list(model["estimates"])
    short = public_model(model)["estimates"][f"e{names.index('c_main') + 1}"]
    assert "HR 0.80" in short["passage"] and len(short["passage"].split()) <= 20 < len(model["estimates"]["c_main"]["passage"].split())
    assert len(short["abstract"]["quote"].split()) <= 20
    none = public_model(model, passage_words=0)["estimates"][f"e{names.index('c_main') + 1}"]
    assert none["passage"] == "" and none["abstract"]["quote"] == "" and none["where"]["text"].startswith("Table 2")
    # A passage that does not hold the number shows nothing about where it comes from.
    assert public_model(model)["estimates"][f"e{names.index('c_two') + 1}"]["passage"] == ""


def test_the_report_link_is_there_only_when_an_address_is_set(store, tmp_path, site):
    folder, _ = site
    question = next(folder.glob("q/thyroid-cancer-glp-1-ras-vs-*"))
    assert "Report a problem" not in (question / "index.html").read_text(encoding="utf-8")
    export_site(store, tmp_path / "with", settings={"report_url": "mailto:evidence@example.org"})
    page = (tmp_path / "with" / "q" / question.name / "index.html").read_text(encoding="utf-8")
    assert "Report a problem" in page and "mailto:evidence@example.org?subject=" in page and "PMID%201001" in page


# ---- the privacy check ----

PAGE = "<!doctype html><html><body><p>{}</p></body></html>"


def _folder(tmp_path, name, text):
    (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("text, problem", [
    ("See c_1a2b3c4d5e for this.", "an internal ID"), ("From s_033df06171", "an internal ID"), ("rkv_00ff00ff00ff", "an internal ID"),
    ("Saved in /Users/someone/project", "a path on this computer"), ("file:///tmp/x", "a path on this computer"),
    ("sk-or-v1-abcdefabcdefabcdef", "a key"), ("api_key=ABCDEFGH12345678", "a key"),
    ("The abstract overclaimed this.", "the word"), ("The authors misreported it.", "the word"), ("There is an error here.", "the word"),
    ("Set it in config.json", "something from the local app"), ("This cost $0.12", "something from the local app")])
def test_the_check_finds_what_must_not_be_published(tmp_path, text, problem):
    found = check(_folder(tmp_path, "index.html", PAGE.format(text)))
    assert len(found) == 1 and problem in found[0] and found[0].startswith("index.html: ")
    assert "abcdefabcdef" not in found[0] and "ABCDEFGH" not in found[0]        # a key is not repeated


def test_the_check_counts_the_words_of_each_passage(tmp_path):
    words = " ".join(["word"] * 21)
    _folder(tmp_path, "index.html", f"<blockquote data-passage>{words}</blockquote><p>{words}</p>")
    assert check(tmp_path) == ["index.html: a passage of 21 words (at most 20)"]
    assert check(tmp_path, passage_words=21) == []
    _folder(tmp_path, "index.html", "<p>fine</p>")
    _folder(tmp_path, "data/estimates.csv", f"study,passage\nA 2020,{words}\n")
    assert check(tmp_path) == ["data/estimates.csv: a passage of 21 words (at most 20)"]
    assert check(tmp_path, passage_words=0) == ["data/estimates.csv: a passage of 21 words (at most 0)"]


def test_the_check_finds_a_long_stretch_of_a_paper_and_the_projects_name(tmp_path):
    paper = " ".join(f"w{i}" for i in range(200))
    part = " ".join(f"w{i}" for i in range(50, 50 + STRETCH + 1))
    _folder(tmp_path, "index.html", PAGE.format(part))
    assert check(tmp_path, full_texts=[paper]) == ["index.html: a long stretch of a paper's text"]
    assert check(tmp_path, full_texts=[paper], titles=[part]) == []              # a title may be given in full
    _folder(tmp_path, "index.html", PAGE.format("From my-private-project"))
    assert check(tmp_path, names=["my-private-project"]) == ["index.html: the project's own name"]
    _folder(tmp_path, "index.html", PAGE.format("someone@example.org"))
    assert check(tmp_path, secrets=["someone@example.org"]) == ["index.html: a value from the settings that must stay private"]


def test_words_of_a_paper_are_not_taken_for_our_own(tmp_path):
    """A title or a passage may say "medication errors"; the site's own words may not."""
    _folder(tmp_path, "index.html", '<p data-paper>Medication errors in cancer care</p><blockquote data-passage>errors</blockquote>')
    assert check(tmp_path) == []


def test_the_check_refuses_other_kinds_of_files(tmp_path):
    _folder(tmp_path, "papers/one.pdf", "x")
    assert check(tmp_path) == ["papers/one.pdf: a kind of file the site should not hold"]


# ---- refusals ----

def test_a_failed_check_leaves_the_last_export_as_it_was(store, tmp_path, monkeypatch):
    from living_evidence.tools.dashboard import public
    folder = tmp_path / "site"
    export_site(store, folder)
    before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    monkeypatch.setattr(public, "check", lambda *a, **k: ["index.html: an internal ID: c_123456"])
    with pytest.raises(ExportRefused) as refused:
        export_site(store, folder)
    assert refused.value.problems == ["index.html: an internal ID: c_123456"]
    assert {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()} == before
    assert [p.name for p in tmp_path.iterdir()] == ["site"]                       # nothing half-made is left


def test_the_export_never_replaces_a_folder_it_did_not_make(store, tmp_path):
    mine = tmp_path / "photos"
    mine.mkdir()
    (mine / "a.txt").write_text("keep")
    with pytest.raises(ExportRefused, match="something other than an earlier export"):
        export_site(store, mine)
    for inside in (store, store / "site", store.parent):
        with pytest.raises(ExportRefused, match="belongs to the project"):
            export_site(store, inside)
    assert (mine / "a.txt").read_text() == "keep"
    export_site(store, tmp_path / "site")
    assert export_site(store, tmp_path / "site")["privacy_check"] == "passed" and (tmp_path / "site" / MARK).is_file()


@pytest.mark.parametrize("settings, problem", [
    ({"passage_words": -1}, "whole number"), ({"passage_words": "20"}, "whole number"), ({"passage_words": True}, "whole number"),
    ({"report_url": "javascript:alert(1)"}, "must start with"), ({"report_url": "http://example.org"}, "must start with")])
def test_settings_that_make_no_sense_are_refused(store, tmp_path, settings, problem):
    with pytest.raises(ExportRefused, match=problem):
        export_site(store, tmp_path / "site", settings=settings)
    assert not (tmp_path / "site").exists()


def test_questions_grouped_before_a_change_are_not_published(tmp_path):
    store = questions_store(tmp_path)
    path = store / "claims" / "c_main.json"
    claim = json.loads(path.read_text(encoding="utf-8"))
    claim["finding"]["value"] = 0.5
    path.write_text(json.dumps(claim), encoding="utf-8")
    with pytest.raises(ExportRefused, match="Run Group by question first"):
        export_site(store, tmp_path / "site")
    (store / "synthesis" / "synthesis.json").unlink()
    with pytest.raises(ExportRefused, match="no questions yet"):
        export_site(store, tmp_path / "site")


# ---- the command ----

def test_the_command_writes_the_site_or_says_why_not(store, tmp_path, monkeypatch, capsys):
    from living_evidence.tools.schema.cli import main
    monkeypatch.chdir(tmp_path)
    assert main(["export-site", "--store", str(store), "--out", str(tmp_path / "site")]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["path"] == str(tmp_path / "site") and result["privacy_check"] == "passed"
    (tmp_path / "config.json").write_text(json.dumps({"public_site": {"passage_words": -3}}))
    assert main(["export-site", "--store", str(store), "--out", str(tmp_path / "site")]) == 1
    assert "The public site was not written" in capsys.readouterr().err
    assert main(["export-site", "--project", "nowhere"]) == 1
    assert "no project at" in capsys.readouterr().err


def test_the_usual_folder_is_beside_the_projects_and_ignored_by_git(store):
    from pathlib import Path
    assert default_folder(store) == store.parent.parent / "public-site" / store.name
    assert "/public-site/" in (Path(__file__).resolve().parents[1] / ".gitignore").read_text().split()
