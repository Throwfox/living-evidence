"""Adding PDFs on the Full text page: one place for all of them, one summary of what became of
each, and nothing lost. The PDFs are real ones, made here and read as the app reads any other."""
import html
import json
import re
import threading

import pytest

from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Study
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import new_state
from living_evidence.webapp.app import create_app

NOW = "2026-12-29T00:00:00+00:00"
PAGE, UPLOAD, DECIDE = (f"/store/demo/step/fulltext{end}" for end in ("", "/upload", "/pdfs"))
TITLES = {"s_1": "GLP-1 receptor agonists and the risk of thyroid cancer",
          "s_2": "Semaglutide and pancreatic cancer in adults with type 2 diabetes",
          "s_3": "Tirzepatide and colorectal cancer in a national cohort",
          "s_4": "Liraglutide and breast cancer among older women with obesity"}
NO_EMAIL = "Unpaywall contact email not configured"
ALL_AT_ONCE = ("Add all your PDFs at once, by drag and drop or by choosing several files. File names don't matter: each PDF "
               "is matched to its study by the DOI or PMID printed in it, or by its title.")


def pdf(*lines):
    import fitz
    with fitz.open() as made:
        page = made.new_page()
        for number, line in enumerate(lines):
            page.insert_text((40, 60 + 20 * number), line, fontsize=9)
        return made.tobytes()


def paper(study, *more, doi=True):
    return pdf(TITLES[study], *([f"https://doi.org/10.1000/{study}"] if doi else []), "Results. HR 1.20 (0.90 to 1.60).", *more)


@pytest.fixture
def project(app_client):
    client, root, config = app_client
    store = root / "demo"
    (store / "studies").mkdir(parents=True)
    for n, (sid, title) in enumerate(TITLES.items(), 1):
        ids = {"pmid": f"4000000{n}"} | ({} if sid == "s_4" else {"doi": f"10.1000/{sid}"})
        write_node(Study(study_id=sid, title=title, year=2020 + n, venue_type="peer-reviewed-journal", identifiers=ids),
                   store / "studies" / f"{sid}.json")
    save_state(new_state(str(store), now=NOW), store)
    why = {"s_1": ["not_found", "closed_access", "doi_oa_not_configured"], "s_2": ["not_found", "access_denied", "doi_oa_not_configured"],
           "s_3": ["not_found", "doi_oa_not_configured"], "s_4": ["not_found"]}
    (store / "fulltext").mkdir()
    (store / "fulltext" / "status.json").write_text(json.dumps({"studies": {
        sid: {"study_id": sid, "checked_at": NOW, "extraction_allowed": False, "disposition": codes[0],
              "observed_dispositions": codes} for sid, codes in why.items()}}))
    return client, store, config


def add(client, study="", **files):
    return client.post(UPLOAD, data={"study_id": study} if study else {}, files=[
        ("files", (name.replace("__", " ") + ".pdf", raw, "application/pdf")) for name, raw in files.items()])


def text(page):
    return " ".join(html.unescape(re.sub(r"<(script|style).*?</\1>|<[^>]+>", " ", page, flags=re.S)).split())


def rows(page, kind="needs-item"):
    return re.findall(rf'<article class="{kind}">.*?</article>', page, re.S)


def result(page):
    return re.search(r'<section class="card" id="fulltext-pdfs">.*?</section>', page, re.S).group(0)


def filed(store):
    index = store / "fulltext" / "index.json"
    return {sid: e["source_filename"] for sid, e in json.loads(index.read_text()).items()} if index.exists() else {}


def waiting(store):
    return sorted(p.name for p in (store / "fulltext" / "ingest").glob("*.pdf"))


# ---- the page before anything is added ----

def test_simple_has_one_search_one_upload_area_and_a_link_on_each_row(project):
    client, _, _ = project
    page = client.get(PAGE).text
    assert page.count("Fetch open full text (free)") == 1 and "Search again" not in page
    assert page.count('type="file"') == 1 and re.search(r'<input type="file"[^>]*\bmultiple\b', page)
    assert ALL_AT_ONCE in text(page)
    found = rows(page)
    assert len(found) == 4 and not any("<form" in row or "Upload" in row for row in found)
    links = dict(re.search(r'<a class="btn secondary" href="([^"]+)" target="_blank" rel="noopener noreferrer">([^<]+)</a>', row).groups()
                 for row in found)
    assert links == {**{f"https://doi.org/10.1000/s_{n}": "Open article (DOI)" for n in (1, 2, 3)},
                     "https://pubmed.ncbi.nlm.nih.gov/40000004/": "Open in PubMed"}
    assert page.index('id="fulltext-add"') < page.index('class="needs-item"')      # at the top of the list


def test_a_reason_that_holds_for_every_study_is_given_once_with_its_fix(project):
    client, _, config = project
    page = client.get(PAGE).text
    top = text(re.search(r'<section class="card" id="step-action">.*?</section>', page, re.S).group(0))
    assert page.count(NO_EMAIL) == 1 and f"{NO_EMAIL}. Add your email address as unpaywall_email in config.json" in top
    assert page.count("No available source found") == 1 and "All 4: No available source found. Open each article" in top
    by_study = {re.search("|".join(TITLES.values()), row).group(0): text(row) for row in rows(page)}
    assert "No open-access copy found" in by_study[TITLES["s_1"]] and "Automated access denied" in by_study[TITLES["s_2"]]
    config.write_text(json.dumps({"unpaywall_email": "someone@example.org"}))
    assert "The address has been added since. Fetch open full text again" in text(client.get(PAGE).text)
    detailed = client.get(PAGE + "?view=detailed").text
    assert detailed.count(NO_EMAIL) == 3                                           # the full list is as it was


# ---- one summary after an upload ----

def test_one_upload_gives_one_summary_and_loses_nothing(project):
    client, store, _ = project
    assert "1 filed" in text(result(add(client, first=paper("s_1")).text))
    page = add(client, a=paper("s_2"), scan=paper("s_3", doi=False), stray=pdf("A paper about something else"),
               again=paper("s_1", "Accepted manuscript"), login=b"<html>Sign in</html>", empty=pdf()).text
    said = text(result(page))
    assert "1 filed · 1 matched by title only · 1 matched no study · 1 already had full text · 1 could not be read · 1 not a PDF" in said
    assert "Extract will include" in said and "stray.pdf" in said and "login.pdf" in said and "empty.pdf" in said
    assert re.search(r"again\.pdf .{0,60}PMID 40000001", said) and re.search(r"a\.pdf .{0,60}PMID 40000002", said)
    assert filed(store) == {"s_1": "first.pdf", "s_2": "a.pdf"}
    assert waiting(store) == ["again.pdf", "empty.pdf", "scan.pdf", "stray.pdf"]


def test_every_count_is_given_after_an_upload_even_when_it_is_none(project):
    client, _, _ = project
    said = text(result(add(client, a=paper("s_1"), b=paper("s_2")).text))
    assert "2 filed · 0 matched by title only · 0 matched no study · 0 already had full text" in said
    assert "not a PDF" not in said and "could not be read" not in said


def test_a_title_only_match_shows_its_study_and_is_filed_on_confirm(project):
    from living_evidence.tools.pipeline.extract_run import local_fulltext_path
    from living_evidence.tools.schema.mdio import read_node
    client, store, _ = project
    page = add(client, scan=paper("s_3", doi=False)).text
    [row] = rows(page, "needs-item pdf")
    assert "scan.pdf" in row and "PMID 40000003" in row and TITLES["s_3"] in row and ">Confirm</button>" in row
    assert not any(TITLES["s_3"] in other for other in rows(page)) and len(rows(page)) == 3     # shown once
    assert "1 more study has a PDF to confirm above" in text(page) and filed(store) == {}
    page = client.post(DECIDE, data={"action": "confirm", "pdf": "scan.pdf", "study_id": "s_3"}).text
    assert "Filed scan.pdf to PMID 40000003." in text(page) and "Confirm</button>" not in page
    assert filed(store) == {"s_3": "scan.pdf"} and waiting(store) == [] and "1 of 4 studies have full text" in page
    study = read_node(store / "studies" / "s_3.json")
    assert local_fulltext_path(store / "fulltext", "s_3", study=study) is not None              # Extract will read it


def test_a_title_only_match_with_another_doi_says_so_before_it_is_confirmed(project):
    client, _, _ = project
    comment = pdf("Comment on", TITLES["s_1"], "https://doi.org/10.1000/comment.7")
    [row] = rows(add(client, comment=comment).text, "needs-item pdf")
    assert "prints another DOI, 10.1000/comment.7" in text(row) and "comment on this paper or another version" in text(row)


def test_pdfs_that_were_not_filed_stay_listed_until_removed(project):
    client, store, config = project
    add(client, stray=pdf("A paper about something else"), other=pdf("One more"))
    from fastapi.testclient import TestClient
    later = TestClient(create_app(str(store.parent), str(config)))                 # the app was started again
    for view in ("simple", "detailed"):
        said = text(result(later.get(f"{PAGE}?view={view}").text))
        assert "2 matched no study" in said and "stray.pdf" in said and "other.pdf" in said and " filed ·" not in said
    page = later.post(DECIDE, data={"action": "remove", "pdf": "stray.pdf"}).text
    assert waiting(store) == ["other.pdf"] and "stray.pdf" not in result(page)
    page = later.post(DECIDE, data={"action": "remove", "pdf": "other.pdf"}).text
    assert waiting(store) == [] and 'id="fulltext-pdfs"' not in page


def test_all_pdfs_of_one_group_can_be_removed_together(project):
    client, store, _ = project
    page = add(client, x=pdf("One"), y=pdf("Two"), scan=paper("s_3", doi=False)).text
    form = re.search(r'<form[^>]*>(?:(?!</form>).)*Remove these 2.*?</form>', page, re.S).group(0)
    names = re.findall(r'name="pdf" value="([^"]+)"', form)
    client.post(DECIDE, data={"action": "remove", "pdf": names})
    assert waiting(store) == ["scan.pdf"]


def test_a_pdf_that_fits_two_studies_asks_which(project):
    client, store, _ = project
    page = add(client, both=pdf(TITLES["s_1"], "10.1000/s_1", "10.1000/s_2")).text
    [row] = rows(page, "needs-item pdf")
    assert "1 matched more than one study" in text(result(page))
    assert re.findall(r'name="study_id" value="(s_\d)"', row) == ["s_1", "s_2"]
    client.post(DECIDE, data={"action": "confirm", "pdf": "both.pdf", "study_id": "s_2"})
    assert filed(store) == {"s_2": "both.pdf"}


def test_a_decision_that_cannot_be_carried_out_says_why_and_changes_nothing(project):
    client, store, _ = project
    add(client, a=paper("s_1"), stray=pdf("Something else"))
    for data, why in (({"pdf": "stray.pdf", "study_id": "s_1"}, "already has full text"),
                      ({"pdf": "gone.pdf", "study_id": "s_2"}, "no longer waiting"),
                      ({"pdf": "../../state.json", "study_id": "s_2"}, "no longer waiting")):
        assert why in text(client.post(DECIDE, data={"action": "confirm", **data}).text)
    client.post(DECIDE, data={"action": "remove", "pdf": "../../state.json"})
    assert (store / "state.json").exists() and waiting(store) == ["stray.pdf"] and filed(store) == {"s_1": "a.pdf"}
    assert client.post(DECIDE, data={"action": "other"}).status_code == 400


def test_pdfs_added_while_a_run_is_going_are_kept_and_filed_later(project):
    client, store, _ = project
    go = threading.Event()
    client.app.state.jobs.start("demo", "extract", store, lambda control: go.wait(10), paid=False)
    page = add(client, a=paper("s_1"), b=paper("s_2")).text
    assert "Extract is running" in text(page) and waiting(store) == ["a.pdf", "b.pdf"] and filed(store) == {}
    assert "2 ready to file" in text(result(page)) and "File these 2" in page
    go.set()
    client.app.state.jobs.wait("demo")
    page = client.post(DECIDE, data={"action": "file"}).text
    assert filed(store) == {"s_1": "a.pdf", "s_2": "b.pdf"} and "2 filed" in text(result(page))


def test_many_pdfs_show_progress_and_hold_up_no_other_page(project, monkeypatch):
    from living_evidence.tools.ingest import run as ingest
    from living_evidence.webapp.routes import fulltext
    client, store, _ = project
    monkeypatch.setattr(fulltext, "PATIENCE_S", 0.05)
    go, plain = threading.Event(), ingest.run_ingest

    def slow(store_dir, **more):
        if not more.get("dry_run"):
            more["on_progress"]({"phase": "file_pdfs", "i": 1, "n": 2, "detail": "a.pdf"})
            assert go.wait(10)
        return plain(store_dir, **more)
    monkeypatch.setattr(ingest, "run_ingest", slow)
    page = add(client, a=paper("s_1"), b=paper("s_2")).text
    assert "Running: Filing PDFs" in text(page) and "a.pdf (1 of 2)" in text(page) and 'id="fulltext-pdfs"' not in page
    assert client.get("/store/demo/run").json()["running"] and client.get("/store/demo/step/extract").status_code == 200
    assert client.post("/store/demo/run/cancel", follow_redirects=False).headers["location"] == PAGE
    go.set()
    client.app.state.jobs.wait("demo")
    page = client.get(PAGE).text                                                    # cancelled: what is left waits
    assert "2 ready to file" in text(result(page)) and "Running" not in text(page)


def test_nothing_chosen_says_so(project):
    client, _, _ = project
    empty = (b'--x\r\nContent-Disposition: form-data; name="files"; filename=""\r\n'
             b"Content-Type: application/octet-stream\r\n\r\n\r\n--x--\r\n")            # as a browser sends it
    page = client.post(UPLOAD, content=empty, headers={"Content-Type": "multipart/form-data; boundary=x"}).text
    assert "Choose one or more PDF files first." in page


# ---- Detailed: an upload for one study ----

def test_detailed_has_an_upload_for_each_missing_study(project):
    client, _, _ = project
    page = client.get(PAGE + "?view=detailed").text
    table = re.search(r'<table id="fulltext-unresolved">.*?</table>', page, re.S).group(0)
    assert re.findall(r'name="study_id" value="(s_\d)"', table) == ["s_1", "s_2", "s_3", "s_4"]
    assert table.count("Upload PDF") == 4 and table.count('type="file"') == 4 and "https://doi.org/10.1000/s_1" in table
    assert ALL_AT_ONCE in text(page)


def test_a_pdf_that_cannot_be_matched_is_filed_to_the_study_it_was_uploaded_for(project):
    client, store, _ = project
    stray = pdf("Poorly recognised text of a scan")
    add(client, scan=stray)
    page = add(client, "s_4", scan=stray).text                                      # the same file, now for a study
    assert filed(store) == {"s_4": "scan.pdf"} and waiting(store) == []
    assert "1 filed" in text(result(page)) and "1 of 4 studies have full text" in page


def test_an_upload_for_one_study_that_prints_another_doi_asks_first(project):
    client, store, _ = project
    page = add(client, "s_2", other=pdf("A paper about something else", "https://doi.org/10.9999/else")).text
    [row] = rows(page, "needs-item pdf")
    assert filed(store) == {} and "PMID 40000002" in row and "prints another DOI, 10.9999/else" in text(row)
    assert "1 to confirm" in text(result(page)) and "0 matched no study" in text(result(page))
    client.post(DECIDE, data={"action": "confirm", "pdf": "other.pdf", "study_id": "s_2"})
    assert filed(store) == {"s_2": "other.pdf"}


def test_an_upload_for_one_study_that_is_another_studys_paper_goes_there_and_says_so(project):
    client, store, _ = project
    page = add(client, "s_2", other=paper("s_1")).text
    assert filed(store) == {"s_1": "other.pdf"}
    assert "other.pdf is the paper of PMID 40000001, so it was filed there and not to PMID 40000002." in text(page)
    assert client.post(UPLOAD, data={"study_id": "s_77"}, files=[("files", ("a.pdf", paper("s_1")))]).status_code == 404


def test_the_demo_shows_no_file_names_and_offers_nothing_to_press(project):
    from fastapi.testclient import TestClient
    client, store, config = project
    add(client, **{"signed-copy": pdf("Something else")})
    visitor = TestClient(create_app(str(store.parent), str(config), read_only=True))
    for view in ("simple", "detailed"):
        page = visitor.get(f"{PAGE}?view={view}").text
        assert "signed-copy" not in page and "config.json" not in page and "https://doi.org/10.1000/s_1" in page
        assert all("disabled" in part for part in re.findall(r"<form.*?</form>", page, re.S) if 'type="file"' in part)
    assert visitor.post(DECIDE, data={"action": "remove", "pdf": "signed-copy.pdf"}).status_code == 403
