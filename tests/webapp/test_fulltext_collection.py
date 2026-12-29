"""Full text is collected on its own page: what the automatic search found and what was
uploaded are listed apart, and Extract reads only what is already there."""
import hashlib
import json

import pytest

from living_evidence.tools.ingest.run import run_ingest
from living_evidence.tools.pipeline.extract_run import run_extract
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Study
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import (PhaseState, PhaseStatus, Picos, Protocol,
                                                new_state, record_extract)
from living_evidence.webapp import pipeline
from living_evidence.webapp.routes.stages import _fulltext_inventory

NOW = "2026-12-02T00:00:00+00:00"
CFG = {"openrouter_api_key": "k"}


def _title(n):
    return f"GLP-1 receptor agonists and cancer outcome number {n} in adults with diabetes"


def _upload(store, n):
    """File a PDF for study n as the Add PDFs form does."""
    folder = store / "fulltext" / "ingest"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"paper-{n}.pdf").write_bytes(b"%PDF-1.4 " + str(n).encode())
    filed = run_ingest(store, pdf_to_text=lambda pdf: (
        f"{_title(n)}\nhttps://doi.org/10.1000/study.{n}\n\n" + "Results. HR 1.20 (0.90-1.60). " * 40))
    assert [item["study_id"] for item in filed["matched"]] == [f"s_{n}"], filed


@pytest.fixture
def project(app_client):
    """s_1 found online, s_2 uploaded, s_3 without full text."""
    client, root, config_path = app_client
    config_path.write_text(json.dumps(CFG), encoding="utf-8")
    store = root / "demo"
    (store / "studies").mkdir(parents=True)
    for n in (1, 2, 3):
        write_node(Study(study_id=f"s_{n}", title=_title(n), venue_type="peer-reviewed-journal",
                         identifiers={"pmid": f"4000000{n}", "doi": f"10.1000/study.{n}"}),
                   store / "studies" / f"s_{n}.json")
    state = new_state(str(store), now=NOW)
    state.protocol = Protocol(research_question="q", picos=Picos(population="adults"),
                              scope_string="s")
    state.phases["find"] = PhaseState(status=PhaseStatus.done, last_run=NOW)
    save_state(state, store)
    version = store / "fulltext" / "versions" / "s_1"
    version.mkdir(parents=True)
    xml = (f'<article><front><article-meta><article-id pub-id-type="pmid">40000001</article-id>'
           f'<article-id pub-id-type="doi">10.1000/study.1</article-id><title-group><article-title>'
           f'{_title(1)}</article-title></title-group></article-meta></front><body><sec><title>'
           f'Results</title><p>HR 1.20 (0.90-1.60).</p></sec></body></article>').encode()
    (version / "a.xml").write_bytes(xml)
    (store / "fulltext" / "index.json").write_text(json.dumps({"s_1": {
        "active_path": "versions/s_1/a.xml", "source": "pmc",
        "sha256": hashlib.sha256(xml).hexdigest(),
        "identity": {"extraction_allowed": True}}}), encoding="utf-8")
    _upload(store, 2)
    return client, store


def _status(store, study_id, **record):
    path = store / "fulltext" / "status.json"
    path.write_text(json.dumps({"schema_version": 1, "updated_at": NOW, "studies": {
        study_id: {"study_id": study_id, "checked_at": NOW, **record}}}), encoding="utf-8")
    return path


def test_uploads_count_as_full_text_and_are_listed_apart(project):
    _, store = project
    inventory = _fulltext_inventory(store)
    assert (inventory["available"], inventory["missing"]) == (2, 1)
    assert [(s["study_id"], s["source_label"]) for s in inventory["automatic_studies"]] == [
        ("s_1", "PubMed Central")]
    assert [(s["study_id"], s["filename"], s["pending"]) for s in inventory["uploaded_studies"]] \
        == [("s_2", "paper-2.pdf", True)]


def test_an_upload_counts_whatever_an_earlier_check_or_another_computer_recorded(project):
    _, store = project
    # Not found online, then uploaded.
    _status(store, "s_2", extraction_allowed=False, disposition="closed_access")
    assert _fulltext_inventory(store)["available"] == 2
    # Imported: the recorded path is on the computer the bundle came from.
    _status(store, "s_2", extraction_allowed=True, disposition="identity_verified",
            source="local", source_path="/Users/someone/else/s_2.txt")
    assert _fulltext_inventory(store)["available"] == 2


def test_an_upload_that_cannot_be_used_is_missing_and_says_why(project):
    _, store = project
    _status(store, "s_2", extraction_allowed=True, disposition="identity_verified",
            observed_dispositions=["identity_verified"])
    text = next((store / "fulltext" / "versions" / "s_2").glob("upload-*.txt"))
    text.write_text("changed afterwards", encoding="utf-8")
    inventory = _fulltext_inventory(store)
    row = next(s for s in inventory["missing_studies"] if s["study_id"] == "s_2")
    assert inventory["uploaded_studies"] == []
    assert row["reasons"] == ["Uploaded file changed, or does not match this study"]
    text.unlink()
    row = next(s for s in _fulltext_inventory(store)["missing_studies"] if s["study_id"] == "s_2")
    assert row["reasons"] == ["Previously recorded source file is missing"]


def test_the_full_text_page_resolves_the_collection(project):
    client, _ = project
    page = client.get("/store/demo/step/fulltext?view=detailed").text
    assert "2 of 3 studies have full text" in page
    automatic = page.split('id="fulltext-automatic"')[1].split("</details>")[0]
    uploaded = page.split('id="fulltext-uploaded"')[1].split("</details>")[0]
    missing = page.split('id="fulltext-unresolved"')[1].split("</table>")[0]
    assert _title(1) in automatic and "PubMed Central" in automatic and _title(2) not in automatic
    assert _title(2) in uploaded and "paper-2.pdf" in uploaded and _title(1) not in uploaded
    assert _title(3) in missing and _title(2) not in missing
    assert 'action="/store/demo/step/fulltext/upload"' in page
    action = page.split('id="step-action"')[1].split("</section>")[0]
    assert "1 study has no full text" in action and "Fetch open full text (free)" in action
    cost = pipeline.cost_if_found(1, CFG)
    assert cost["expected"] > 0 and f"${cost['expected']:.2f}" in action


def test_extract_points_to_the_full_text_page_and_prices_only_what_is_there(project):
    client, _ = project
    page = client.get("/store/demo/step/extract").text
    assert "would look" not in page and "if every one" not in page
    assert "Fetch open full text" not in page
    assert '<a href="/store/demo/step/fulltext">Full text</a>' in page
    assert "1 study has no full text" in page              # the same count as Full text
    assert "2 studies would be extracted" in page


def test_a_web_extract_run_does_not_look_online(project, monkeypatch):
    from living_evidence.tools.schema import steps
    _, store = project
    seen = {}
    monkeypatch.setattr(steps, "extract_step", lambda *a, **kw: seen.update(kw) or {})
    from types import SimpleNamespace
    pipeline.runner("extract", store, CFG, store / "c.json")(SimpleNamespace(on_progress=None))
    assert seen["look_online"] is False


class _NoFindings:
    def extract(self, *args, **kwargs):
        return []


def test_extracting_without_looking_online_keeps_what_the_last_search_recorded(project, monkeypatch):
    from living_evidence.tools.sources import doi_oa

    def no_network(*args, **kwargs):
        raise AssertionError("must not look online")

    monkeypatch.setattr(doi_oa, "_default_fetch", no_network)
    _, store = project
    path = _status(store, "s_3", extraction_allowed=False, disposition="closed_access")
    before = path.read_bytes()
    result = run_extract(store, _NoFindings(), fetch=no_network, openalex_fetch=no_network,
                         pmc_cloud_fetch=no_network, look_online=False)
    assert [s["study_id"] for s in result["needs_fulltext"]] == ["s_3"]
    assert result["studies_extracted"] == 2
    assert path.read_bytes() == before


def test_an_extraction_that_did_not_look_online_leaves_full_text_to_run(project):
    _, store = project
    state = load_state(store)
    record_extract(state, {"studies_extracted": 1, "looked_online": False}, now=NOW)
    assert pipeline.step_status("fulltext", store, state) == "to run"
    record_extract(state, {"studies_extracted": 1}, now=NOW)       # as the command line does
    assert pipeline.step_status("fulltext", store, state) == "done"


def test_the_study_page_sees_its_full_text(project):
    client, _ = project
    assert "full text: yes" in client.get("/store/demo/studies/s_2").text
    assert "full text: no" in client.get("/store/demo/studies/s_3").text
