"""The "Back up & share" page: share, back up, open, and the list of everything saved."""
import json
import re

import pytest

from living_evidence.tools.state import saved
from living_evidence.tools.state.io import load_state, save_state
from tests.webapp.test_project_page import _synthesised

PAGE = "/store/demo/saved"
OLD_WORDS = re.compile(r"checkpoint(?!-bundles)|mismatch|normali[sz]|canonicali[sz]|create bundle", re.I)


@pytest.fixture
def demo(app_client, tmp_path):
    client, stores_root, _ = app_client
    client.app.state.bundles_root = tmp_path / "checkpoint-bundles"
    return client, _synthesised(stores_root)


def content(html):
    """What a person reads on the page, without addresses and scripts."""
    html = html.split('<main class="content', 1)[1]
    html = re.sub(r"<script.*?</script>|<style.*?</style>", "", html, flags=re.S)
    return re.sub(r"<[^>]+>", " ", html)


def do(client, path, **data):
    done = client.post(path, data=data, follow_redirects=False)
    client.app.state.jobs.wait("demo")
    return done


def test_the_page_offers_the_three_actions_in_plain_words(demo):
    client, store = demo
    do(client, f"{PAGE}/backup", name="One")
    text = client.get(PAGE).text
    for words in ("Share this project", "Back up this project", "Open a shared project",
                  "with no model calls needed", "Contains article full text", "approved storage",
                  "Everything saved", "used by"):
        assert words in text
    assert re.search(r'value="GLP-1 and cancer · \w{3} \d{1,2}, \d{4}"', text)
    assert not OLD_WORDS.search(content(text))
    assert ">Back up &amp; share</a>" in text and ">Checkpoints<" not in text
    for old in ("checkpoints", "checkpoints/export"):
        moved = client.get(f"/store/demo/{old}", follow_redirects=False)
        assert moved.status_code in (303, 307, 308) and moved.headers["location"] == PAGE


def test_sharing_in_one_click(demo):
    client, store = demo
    done = do(client, f"{PAGE}/share", name="For Dana <1>")
    assert done.status_code == 303 and done.headers["location"] == PAGE
    [path] = client.app.state.bundles_root.glob("*.lecp.zip")
    text = client.get(PAGE).text
    assert "Ready to share: For Dana &lt;1&gt;" in text and str(path.resolve()) in text
    assert path.name in text and saved.list_packages(path.parent)[0]["sha256"] in text
    assert "Show in Finder" not in text                         # not on this computer
    got = client.get(f"/checkpoint-bundles/{path.name}/download")
    assert got.content == path.read_bytes() and "attachment" in got.headers["content-disposition"]
    assert not (store / "_checkpoints").exists() or not list((store / "_checkpoints").iterdir())


def test_show_in_finder_only_on_this_computer(demo):
    client, store = demo
    do(client, f"{PAGE}/share", name="P")
    shown = []
    assert client.post("/checkpoint-bundles/P.lecp.zip/show", data={"slug": "demo"}).status_code == 404
    client.app.state.show_file = shown.append
    assert "Show in Finder" in client.get(PAGE).text
    done = client.post("/checkpoint-bundles/P.lecp.zip/show", data={"slug": "demo"}, follow_redirects=False)
    assert done.status_code == 303 and done.headers["location"] == PAGE
    assert [p.name for p in shown] == ["P.lecp.zip"]


def test_sharing_before_the_findings_are_grouped(demo):
    client, store = demo
    (store / "synthesis" / "synthesis.json").unlink()
    text = client.get(PAGE).text
    assert "Group by question" in content(text) and re.search(r"<button[^>]*disabled[^>]*>Share this project", text)
    do(client, f"{PAGE}/share", name="P")
    assert "Group by question" in content(client.get(PAGE).text)
    assert not list(client.app.state.bundles_root.glob("*.lecp.zip"))


def test_an_outdated_dashboard_is_said_before_sharing(demo):
    client, store = demo
    assert "out of date" not in content(client.get(PAGE).text)
    (store / "synthesis" / "synthesis.json").touch()
    import os
    os.utime(store / "dashboard.html", (1, 1))
    assert "dashboard is out of date" in content(client.get(PAGE).text)


def test_back_up_restore_and_delete(demo):
    client, store = demo
    do(client, f"{PAGE}/backup", name="Good one", note="before <edits>")
    text = client.get(PAGE).text
    assert "Backup saved: Good one" in text and "before &lt;edits&gt;" in text
    key = saved.list_backups(store)[0]["key"]
    claim = store / "claims" / "c_1.json"
    claim.unlink()
    ask = content(client.get(f"{PAGE}?restore={key}").text)
    assert "Good one" in ask and "saved first" in ask and "1 finding" in ask
    assert do(client, f"{PAGE}/{key}/restore").status_code == 400 and not claim.exists()      # not confirmed
    do(client, f"{PAGE}/{key}/restore", confirm="yes")
    assert claim.is_file()
    text = client.get(PAGE).text
    assert "Restored: Good one" in text and "Before restoring “Good one”" in text
    assert "cannot be undone" in content(client.get(f"{PAGE}?delete={key}").text)
    assert do(client, f"{PAGE}/{key}/delete").status_code == 400
    assert do(client, f"{PAGE}/{key}/delete", confirm="yes").status_code == 303
    assert [r["name"] for r in saved.list_backups(store)] == ["Before restoring “Good one”"]
    only = saved.list_backups(store)[0]["key"]
    assert "only backup" in content(client.get(f"{PAGE}?delete={only}").text)
    for missing in ("dashboard.99", "..%2F..%2Fx.1"):
        assert client.post(f"{PAGE}/{missing}/delete", data={"confirm": "yes"}).status_code == 404


def test_a_restore_that_changes_the_protocol_says_so(demo):
    client, store = demo
    do(client, f"{PAGE}/backup", name="Old")
    state = load_state(store)
    state.protocol.version = 3
    save_state(state, store)
    key = saved.list_backups(store)[0]["key"]
    assert "protocol goes back from version 3 to version 1" in content(client.get(f"{PAGE}?restore={key}").text)


def test_one_thing_at_a_time(demo):
    import threading
    client, store = demo
    do(client, f"{PAGE}/backup", name="One")
    key = saved.list_backups(store)[0]["key"]
    release = threading.Event()
    client.app.state.jobs.start("demo", "extract", store, lambda control: release.wait(20), paid=False)
    try:
        assert "Extract is running" in content(client.get(PAGE).text)
        for path in ("backup", "share", f"{key}/restore", f"{key}/delete"):
            done = client.post(f"{PAGE}/{path}", data={"confirm": "yes"}, follow_redirects=False)
            assert "Extract%20is%20running" in done.headers["location"], path
    finally:
        release.set()
        client.app.state.jobs.wait("demo")
    assert len(saved.list_backups(store)) == 1


def test_a_restore_waits_for_a_run_started_in_a_terminal(demo):
    from datetime import datetime, timezone
    client, store = demo
    do(client, f"{PAGE}/backup", name="One")
    key = saved.list_backups(store)[0]["key"]
    frame = {"phase": "extract", "done": False, "updated": datetime.now(timezone.utc).isoformat()}
    (store / ".progress.json").write_text(json.dumps(frame), encoding="utf-8")
    done = do(client, f"{PAGE}/{key}/restore", confirm="yes")
    assert "terminal" in done.headers["location"] and len(saved.list_backups(store)) == 1


def test_other_pages_point_here_while_it_runs(demo):
    import threading
    client, store = demo
    release = threading.Event()
    client.app.state.jobs.start("demo", "backup", store, lambda control: release.wait(20), paid=False)
    try:
        for page in ("/store/demo", "/store/demo/step/extract"):
            text = client.get(page).text
            assert f'href="{PAGE}"' in text and "/step/backup" not in text and "Backup" in text
    finally:
        release.set()
        client.app.state.jobs.wait("demo")


def test_a_failure_is_said_in_plain_words(demo, monkeypatch):
    client, store = demo
    monkeypatch.setattr(saved, "save_backup",
                        lambda *a, **k: (_ for _ in ()).throw(saved.SavedError("Not enough free space: x")))
    do(client, f"{PAGE}/backup", name="One")
    text = content(client.get(PAGE).text)
    assert "Not enough free space: x" in text and "SavedError" not in text


def test_a_backup_can_be_downloaded_and_opened_elsewhere(demo):
    client, store = demo
    do(client, f"{PAGE}/backup", name="Take away")
    key = saved.list_backups(store)[0]["key"]
    got = client.get(f"{PAGE}/{key}/download")
    assert got.status_code == 200 and 'Take-away.lecp.zip' in got.headers["content-disposition"]
    assert not list(client.app.state.bundles_root.glob("*"))
    done = client.post("/checkpoint-bundles/open", data={"project_name": "Second"}, follow_redirects=False,
                       files={"file": ("Take-away.lecp.zip", got.content, "application/zip")})
    assert done.status_code == 303 and done.headers["location"].startswith("/store/second/dashboard/view?app=/store/second")
    assert "Take%20away" in done.headers["location"] and 'id="workflow"' in client.get(done.headers["location"]).text
    page = client.get("/store/second").text
    assert "Next step" in page and not OLD_WORDS.search(content(page))


def test_a_shared_project_opens_on_the_reader_view(demo, monkeypatch):
    from living_evidence.tools.dashboard import build
    client, store = demo
    (store / "synthesis").mkdir(exist_ok=True)
    (store / "synthesis" / "synthesis.json").write_text('{"questions": [], "counts": {}}')
    (store / "dashboard.html").write_text("made by an earlier version")
    monkeypatch.setattr(build, "build_dashboard", lambda s: (s / "dashboard.html").write_text('new id="workflow" page'))
    do(client, f"{PAGE}/share", name="P")
    done = client.post("/checkpoint-bundles/open", data={"bundle_name": "P.lecp.zip", "project_name": "Reader"},
                       follow_redirects=False)
    assert done.headers["location"].startswith("/store/reader/dashboard/view?app=/store/reader&notice=")
    assert 'id="workflow"' in client.get(done.headers["location"]).text      # an older page is drawn anew

    def broken(_store):
        raise ValueError("no")
    monkeypatch.setattr(build, "build_dashboard", broken)
    done = client.post("/checkpoint-bundles/open", data={"bundle_name": "P.lecp.zip", "project_name": "Other"},
                       follow_redirects=False)
    assert done.headers["location"].startswith("/store/other?notice=")


def test_opening_a_package_from_the_folder(demo, app_client):
    client, store = demo
    stores_root = app_client[1]
    do(client, f"{PAGE}/share", name="P")
    text = client.get(PAGE).text
    assert '<option value="P.lecp.zip"' in text
    assert re.search(r'>P · \w{3} \d{1,2}, \d{4} \(', text)
    taken = client.post("/checkpoint-bundles/open", data={"bundle_name": "P.lecp.zip", "project_name": "GLP-1 and cancer"})
    assert taken.status_code == 409 and "already exists" in taken.text
    # With no name given, a free one is found.
    done = client.post("/checkpoint-bundles/open", data={"bundle_name": "P.lecp.zip"}, follow_redirects=False)
    assert done.status_code == 303
    assert load_state(stores_root / "glp-1-and-cancer-2").project_name == "GLP-1 and cancer (2)"
    assert client.post("/checkpoint-bundles/open", data={}).status_code == 409
    assert client.post("/checkpoint-bundles/open", data={"bundle_name": "../P.lecp.zip"}).status_code == 400


def test_a_damaged_upload_is_refused_and_not_kept(demo):
    client, store = demo
    for name, words in (("x.lecp.zip", "damaged or incomplete"), ("x.zip", ".lecp.zip")):
        sent = client.post("/checkpoint-bundles/open", files={"file": (name, b"broken", "application/zip")},
                           data={"project_name": "New", "slug": "demo"})
        assert sent.status_code == 409 and words in content(sent.text)
        assert "Back up &amp; share" in sent.text               # still on the project's page
    assert not list(client.app.state.bundles_root.glob("*")) and not (store.parent / "new").exists()


def test_an_upload_does_not_replace_a_package_with_the_same_name(demo):
    client, store = demo
    do(client, f"{PAGE}/share", name="P")
    path = client.app.state.bundles_root / "P.lecp.zip"
    original = path.read_bytes()
    do(client, f"{PAGE}/share", name="Other")
    other = (path.parent / "Other.lecp.zip").read_bytes()
    for project, sent, files in (("A", original, 2), ("B", other, 3)):       # the same file is not kept twice
        client.post("/checkpoint-bundles/open", data={"project_name": project},
                    files={"file": ("P.lecp.zip", sent, "application/zip")})
        assert path.read_bytes() == original and len(list(path.parent.glob("*.lecp.zip"))) == files


def test_deleting_a_shared_package(demo):
    client, store = demo
    do(client, f"{PAGE}/share", name="P")
    assert "cannot be undone" in content(client.get(f"{PAGE}?delete=P.lecp.zip").text)
    url = "/checkpoint-bundles/P.lecp.zip/delete"
    assert client.post(url, data={"slug": "demo"}).status_code == 400
    assert client.post(url, data={"slug": "demo", "confirm": "yes"}, follow_redirects=False).status_code == 303
    assert not list(client.app.state.bundles_root.glob("*.lecp.zip"))
    assert client.post(url, data={"slug": "demo", "confirm": "yes"}).status_code == 404


def test_from_the_project_list(demo):
    client, store = demo
    home = client.get("/").text
    assert "Open a shared project" in home and "Import checkpoint" not in home
    page = client.get("/checkpoint-bundles/import")
    assert page.status_code == 200 and "Open a shared project" in page.text
    assert not OLD_WORDS.search(content(page.text))


def test_times_and_sizes():
    from living_evidence.webapp.routes.saved import local_time, size
    assert re.fullmatch(r"\w{3} \d{1,2}, 2026, \d{1,2}:\d\d [AP]M", local_time("2026-12-27T04:30:35+00:00"))
    assert local_time("bad") == "unknown"
    assert [size(n) for n in (0, 999, 165_400_000, 4_040_000_000)] == ["0 KB", "1 KB", "165 MB", "4.0 GB"]
