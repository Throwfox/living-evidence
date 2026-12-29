"""What the dashboard and the public site say about a finding added by hand, about the
abstract, and about studies that wait for their full text."""
import csv
import io
import json
import re

import pytest

from living_evidence.tools.dashboard.model import abstract_status, build_model
from living_evidence.tools.dashboard.public import _tables, export_site, public_model
from living_evidence.tools.dashboard.render import AppLinks, Pages, PublicLinks, _pack, read_model
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import AddedByHand, EvidenceSpan, Finding, HeadlineClaim, HeadlineFidelity
from tests.dashboard_stores import _change, questions_store
from tests.test_synthesis_run import SOURCE, VOCAB

THYROID = "thyroid-cancer-glp-1-ras-vs-dpp-4-inhibitors-type-2-diabetes"
PASSAGE = "Among the users of the second drug the risk was higher (HR 1.20)."


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    root = questions_store(tmp_path_factory.mktemp("hand"))
    from types import SimpleNamespace
    s = SimpleNamespace(root=root)
    claim = read_node(root / "claims" / "c_two.json")
    _change(s, "c_two", finding=Finding(effect="HR", value=1.20, quote=PASSAGE),
            evidence=[EvidenceSpan(field="finding", quote=PASSAGE, chunk_id="added-by-hand", section="Abstract",
                                   document_sha256="d", valid=True)],
            added_by_hand=AddedByHand(at="2026-12-29T10:00:00+00:00", place="abstract", note="privatenote seven"))
    assert claim.added_by_hand is None
    from living_evidence.tools.synthesis.labels import EstimateLabel, inputs_sha256, label_inputs, write_label
    write_label(root, EstimateLabel(
        claim_id="c_two", study_id="s_2", source=SOURCE, analysis_type="unclear", adjustment="unadjusted",
        inputs_sha256=inputs_sha256(label_inputs(read_node(root / "claims" / "c_two.json"))),
        population_scope="whole", orientation="as_listed"))
    from living_evidence.tools.synthesis.profile import load_profile
    from living_evidence.tools.synthesis.synthesize import run_synthesis
    run_synthesis(root, load_profile(), VOCAB)
    return root


@pytest.fixture(scope="module")
def model(store):
    return build_model(store)


def _question(model):
    return next(q for q in model["questions"] if q["slug"].startswith(THYROID))


def _text(html):
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S)
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_the_dashboard_and_the_public_site_say_added_by_hand(model):
    row = next(r for r in _question(model)["rows"] if r["estimate"] == "c_two")
    assert "Added by hand" in [label["text"] for label in row["labels"]]
    assert any("added it by hand" in note for note in row["notes"])
    others = [r for q in model["questions"] for r in q["rows"] if r["estimate"] != "c_two"]
    assert not any(label["text"] == "Added by hand" for r in others for label in r["labels"])
    mine = Pages(model, "internal", marks={})
    raw = mine.question(_question(model), AppLinks("demo"))
    inside = _text(raw)
    made = public_model(model)
    outside = _text(Pages(made, "public").question(_question(made), PublicLinks(2)))
    for page in (inside, outside):
        assert "Added by hand" in page and "The abstract" in page and "HR 1.20" in page
    # The note is for the people who work on the project.
    assert "privatenote seven" in raw and "privatenote seven" not in Pages(made, "public").question(_question(made), PublicLinks(2))
    listed = _text(mine.findings(AppLinks("demo"), {}))
    assert listed.count("Added by hand") == 1


def test_the_public_tables_say_it_too_and_the_check_passes(store, tmp_path):
    result = export_site(store, tmp_path / "site", config={})
    assert result["privacy_check"] == "passed"
    rows = list(csv.DictReader(io.StringIO((tmp_path / "site/data/estimates.csv").read_text(encoding="utf-8-sig"))))
    assert {r["pmid"] for r in rows if r["added_by_hand"] == "yes"} == {"1002"}
    assert {r["added_by_hand"] for r in rows} == {"yes", "no"}


def test_a_number_that_has_its_own_finding_makes_no_other_finding_different(store):
    """The abstract prints HR 0.80 (0.60 to 0.95), which is a finding of its own. An earlier
    check tied the same words to the sensitivity analysis as well."""
    path = store / "studies" / "s_1.json"
    study = read_node(path)
    text = "Risk was lower (HR 0.80 vs. 1, 95% CI 0.60 to 0.95)."
    write_node(study.model_copy(update={"headline_fidelity": HeadlineFidelity(headline_claims=[
        HeadlineClaim(text=text, kind="result", verdict="overclaim", mapped_claim_ids=["c_sens"])])}), path)
    try:
        found = build_model(store)["estimates"]
        assert found["c_main"]["abstract"]["status"] == "same" and found["c_sens"]["abstract"]["status"] == "not"
    finally:
        write_node(study, path)


def test_what_the_abstract_line_rests_on():
    abstract = "Risk was lower with the drug (HR 0.8). It was HR 0.70 (0.50-0.90) in women."
    said = {"value": 0.8, "interval": [0.6, 0.95]}
    assert abstract_status(None, said, None) is None and abstract_status(abstract, {"value": None}, None) is None
    assert abstract_status(abstract, said, None) == {"status": "not", "quote": ""}
    match = {"status": "same", "value": 0.8, "text": "Risk was lower with the drug (HR 0.8)."}
    assert abstract_status(abstract, said, match) == {"status": "same", "quote": match["text"]}
    assert abstract_status(abstract, said, {**match, "status": "different"})["status"] == "different"
    # The number and its interval in one sentence need no check to have run.
    women = abstract_status(abstract, {"value": 0.7, "interval": [0.5, 0.9]}, None)
    assert women == {"status": "same", "quote": "It was HR 0.70 (0.50-0.90) in women."}


def _band(model, mode):
    made = public_model(model) if mode == "public" else model
    pages = Pages(made, mode) if mode == "public" else Pages(made, mode, marks={})
    links = PublicLinks(0) if mode == "public" else AppLinks("demo")
    return _text(pages.index(links)), _text(pages.about(links))


def test_no_page_claims_that_results_were_read_from_abstracts(store):
    """A study without full text has no findings, so it is not on the dashboard at all."""
    folder = store / "fulltext"
    folder.mkdir(exist_ok=True)
    for i in range(1, 7):
        (folder / f"s_{i}.txt").write_text("The full text.", encoding="utf-8")
    for i in (7, 8):
        write_node(read_node(store / "studies" / "s_1.json").model_copy(update={
            "study_id": f"s_{i}", "title": f"Study {i}", "claims": [], "identifiers": {"pmid": str(1000 + i)}}),
            store / "studies" / f"s_{i}.json")
    extracted = store / "claims" / "c_two_read.json"               # s_2 was read too, not only added to
    by_hand = read_node(store / "claims" / "c_two.json")
    write_node(by_hand.model_copy(update={"claim_id": "c_two_read", "added_by_hand": None}), extracted)
    try:
        model = build_model(store)
        assert model["counts"]["studies"] == 6 and model["counts"]["full_text"] == 6 and model["counts"]["waiting"] == 2
        for mode in ("internal", "public"):
            index, about = _band(model, mode)
            assert "6 studies Read in full text. 2 more wait for their full text." in index
            assert "from their abstract" not in index + about and "or the abstract where" not in about
            assert "Results are read from the full text of each paper" in about
        # The table of studies and the filters list the 6 studies the pages speak of.
        public = public_model(model)
        assert {name: len(rows) for name, _, rows, _ in _tables(public)}["studies.csv"] == 6
        assert sum(s["used"] for s in public["studies"]) == 6
        (folder / "s_7.txt").write_text("The full text.", encoding="utf-8")
        assert "1 more waits for its full text." in _band(build_model(store), "internal")[0]
        # A result added by hand from an abstract does not mean that the paper was read.
        hand = store / "claims" / "c_hand.json"
        write_node(by_hand.model_copy(update={"claim_id": "c_hand", "study_id": "s_8"}), hand)
        counts = build_model(store)["counts"]
        hand.unlink()
        assert counts["waiting"] == 1 and counts["full_text"] == 6
        (folder / "s_8.txt").write_text("The full text.", encoding="utf-8")
        assert "6 studies Read in full text" in _band(build_model(store), "internal")[0]
        assert "wait" not in _band(build_model(store), "public")[0]
    finally:
        extracted.unlink()
        for i in (7, 8):
            (store / "studies" / f"s_{i}.json").unlink()
        for path in folder.iterdir():
            path.unlink()


def test_a_saved_dashboard_from_before_still_opens(model):
    old = json.loads(json.dumps(model))
    old["counts"].pop("waiting")
    for estimate in old["estimates"].values():
        estimate.pop("by_hand")
    assert "6 studies" in _text(Pages(old, "internal", marks={}).index(AppLinks("demo")))
    Pages(old, "internal", marks={}).question(_question(old), AppLinks("demo"))


@pytest.mark.parametrize("mode", ["internal", "public"])
def test_a_dashboard_built_before_these_fields_still_opens(store, tmp_path, mode):
    """The app draws its pages from the model inside dashboard.html, which stays as it is until
    the Dashboard step runs again, and a shared bundle can bring an older one."""
    old = json.loads(json.dumps(build_model(store)))
    del old["counts"]["waiting"]
    old["counts"]["full_text"] = old["counts"]["studies"]           # every paper was read, as in most projects
    for study in old["studies"]:
        del study["used"]
    for estimate in old["estimates"].values():
        del estimate["by_hand"]
    path = tmp_path / "dashboard.html"
    path.write_text(f'<script type="application/octet-stream" id="le-model">{_pack(old)}</script>', encoding="utf-8")
    model = read_model(path)
    if mode == "public":
        pages, links = Pages(public_model(model), mode), PublicLinks(0)
    else:
        pages, links = Pages(model, mode, marks={}), AppLinks("demo")
        assert "Added by hand" not in _text(pages.findings(links, {}))
    drawn = [pages.index(links), pages.about(links), *(pages.question(q, links) for q in pages.model["questions"])]
    assert all("</html>" in page for page in drawn)
    assert "wait for full text" not in _text(drawn[0])
