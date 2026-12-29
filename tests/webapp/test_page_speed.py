"""A page must not read the whole project again to say what it said a moment ago."""
import os
import time
from collections import Counter
from pathlib import Path

import pytest

from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Finding, Study, VenueType
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import PhaseStatus, new_state
from living_evidence.webapp import first_look

NOW = "2026-12-27T00:00:00+00:00"
FINDINGS = 40
PAGES = ("", "/step/find", "/step/fulltext", "/step/extract", "/step/fidelity", "/step/code",
         "/step/label", "/step/synthesize", "/step/dashboard", "/step/refresh")


def _claim(i, value=0.8):
    return Claim(claim_id=f"c_{i}", study_id=f"s_{i % 4}", frame="PICO",
                 intervention=Facet(label="GLP-1 RA"), comparator=Facet(label="DPP-4 inhibitor"),
                 outcome=Facet(label=f"outcome {i}"), population=Facet(label="type 2 diabetes"),
                 finding=Finding(direction="decrease", effect="HR", value=value, quote=f"HR {value}"))


@pytest.fixture
def project(app_client):
    client, root, _ = app_client
    store = root / "demo"
    for name in ("studies", "claims"):
        (store / name).mkdir(parents=True)
    for i in range(4):
        write_node(Study(study_id=f"s_{i}", venue_type=VenueType.peer_reviewed_journal, study_type="primary",
                         title=f"Study {i}", identifiers={"pmid": str(100 + i)},
                         claims=[f"c_{n}" for n in range(FINDINGS) if n % 4 == i]),
                   store / "studies" / f"s_{i}.json")
    for i in range(FINDINGS):
        write_node(_claim(i), store / "claims" / f"c_{i}.json")
    state = new_state(str(store), now=NOW)
    for phase in ("find", "extract"):
        state.phases[phase].status, state.phases[phase].last_run = PhaseStatus.done, NOW
    save_state(state, store)
    time.sleep(0.06)                       # nothing written a moment ago is kept
    return client, store


@pytest.fixture
def reads(monkeypatch):
    """How many of the project's findings and studies are opened."""
    seen, plain = Counter(), Path.open

    def counting(self, *args, **kwargs):
        if self.parent.name in ("claims", "studies") and "r" in (args[0] if args else kwargs.get("mode", "r")):
            seen[self.parent.name] += 1
        return plain(self, *args, **kwargs)
    monkeypatch.setattr(Path, "open", counting)
    return seen


@pytest.mark.parametrize("page", [page + view for page in PAGES for view in ("", "?view=detailed")])
def test_a_second_visit_reads_no_finding_again(project, reads, page):
    client, _ = project
    first = client.get(f"/store/demo{page}")
    assert first.status_code == 200
    reads.clear()
    assert client.get(f"/store/demo{page}").text == first.text
    assert not reads


def test_after_one_finding_changes_only_that_one_is_read(project, reads):
    client, store = project
    client.get("/store/demo")
    write_node(_claim(3, value=0.5), store / "claims" / "c_3.json")
    time.sleep(0.06)
    reads.clear()
    client.get("/store/demo")
    assert reads["claims"] <= 2


def test_a_change_made_outside_the_app_shows_at_once(project):
    client, store = project
    assert f"{FINDINGS} findings to send" in client.get("/store/demo/step/label").text
    (store / "claims" / "c_0.json").unlink()
    assert f"{FINDINGS - 1} findings to send" in client.get("/store/demo/step/label").text


BROWSER = {"Accept": "text/html,application/xhtml+xml"}


def test_a_browser_sees_the_page_at_once_while_the_work_goes_on(project, monkeypatch):
    client, _ = project
    monkeypatch.setattr(first_look, "PATIENCE_S", 0.0)
    page = client.get("/store/demo", headers=BROWSER)
    assert page.status_code == 200 and "checking" in page.text
    assert page.headers["cache-control"] == "no-store"
    for status in (">done<", ">to run<", ">out of date<", ">waiting<"):
        assert status not in page.text                       # nothing is said before it is known
    full = client.get("/store/demo")
    assert ">to run<" in full.text and "checking" not in full.text


@pytest.mark.parametrize("page", ["/", "/store/demo/step/code", "/store/demo/saved"])
def test_other_pages_do_too(project, monkeypatch, page):
    client, _ = project
    monkeypatch.setattr(first_look, "PATIENCE_S", 0.0)
    assert "checking" in client.get(page, headers=BROWSER).text
    monkeypatch.setattr(first_look, "PATIENCE_S", 30)
    assert "checking" not in client.get(page, headers=BROWSER).text


def test_a_missing_project_is_still_not_found(project):
    client, _ = project
    assert client.get("/store/none", headers=BROWSER).status_code == 404


def test_excluding_a_study_rewrites_only_what_it_changes(project):
    from living_evidence.tools.pipeline.extract_run import _sync_claim_hierarchy
    from living_evidence.tools.review.screening import change_decision, undo_decision
    _, store = project
    _sync_claim_hierarchy(store)
    old = 1_000_000_000

    def files():
        return {p: p.stat().st_mtime_ns for d in ("claim_families", "estimands") for p in (store / d).glob("*.json")}
    for path in files():
        os.utime(path, ns=(old, old))
    before = {p: p.read_bytes() for p in files()}
    change_decision(store, "s_1", "exclude", note="off topic")
    after = files()
    gone = before.keys() - after.keys()
    assert gone and {t for p, t in after.items() if p.read_bytes() == before.get(p)} == {old}
    undo_decision(store, "s_1")
    assert {p: p.read_bytes() for p in files()} == before
