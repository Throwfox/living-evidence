import json
from urllib.parse import quote

from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import (
    PhaseState, PhaseStatus, Picos, Protocol, new_state,
)


def test_home_lists_no_stores_initially(app_client):
    client, stores_root, config_path = app_client
    r = client.get("/")
    assert r.status_code == 200
    assert "Your project library is empty" in r.text
    assert "Living Evidence Synthesis" in r.text
    assert "A workspace for finding, reviewing, and synthesizing research evidence." in r.text
    assert 'id="project-name" name="slug"' in r.text


def test_create_project_generates_slug_and_persists_name_and_query(app_client):
    client, stores_root, config_path = app_client
    r = client.post("/stores", data={
        "slug": "GLP-1 and Cancer Risk",
        "query": "glp-1 cancer",
    }, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/store/glp-1-and-cancer-risk"
    overview = client.get(r.headers["location"])
    assert overview.status_code == 200
    assert "GLP-1 and Cancer Risk" in overview.text
    state = json.loads(
        (stores_root / "glp-1-and-cancer-risk" / "state.json").read_text(encoding="utf-8"))
    assert state["project_name"] == "GLP-1 and Cancer Risk"
    assert state["query"] == "glp-1 cancer"


def test_home_lists_project_name_and_initial_query(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"project_name": "Cancer outcomes"})
    r = client.get("/")
    assert "Cancer outcomes" in r.text
    assert 'href="/store/cancer-outcomes"' in r.text
    assert 'class="project-continue">Continue' in r.text
    assert 'aria-label="Delete Cancer outcomes"' in r.text
    assert 'title="Delete project">&times;</button>' in r.text


def test_project_library_status_updates_when_protocol_is_set_up(app_client):
    client, stores_root, _ = app_client
    client.post("/stores", data={
        "slug": "Evidence project",
        "query": "initial query",
    })
    store = stores_root / "evidence-project"
    state = load_state(store)

    library = client.get("/")
    assert "Protocol not set up" in library.text
    assert "initial query" not in library.text

    state.protocol = Protocol(
        research_question="Does treatment affect the outcome?",
        picos=Picos(population="Adults"),
        scope_string="Adults receiving treatment",
    )
    save_state(state, store)

    library = client.get("/")
    assert "Next: Find &amp; screen" in library.text
    assert "initial query" not in library.text
    assert "Does treatment affect the outcome?" not in library.text

    state.phases["find"] = PhaseState(status=PhaseStatus.done)
    save_state(state, store)
    library = client.get("/")
    assert "Next: Full text" in library.text
    assert "Next: Find &amp; screen" not in library.text


def test_legacy_project_name_is_shown_without_reformatting(app_client):
    client, stores_root, config_path = app_client
    legacy_name = "UI Test - GLP-1 and Cancer Risk"
    store = stores_root / legacy_name
    save_state(new_state(str(store), now="2026-10-14T00:00:00Z"), store)

    library = client.get("/")
    assert legacy_name in library.text
    assert "Ui Test Glp 1 And Cancer Risk" not in library.text

    from urllib.parse import quote
    overview = client.get(f"/store/{quote(legacy_name, safe='')}")
    assert overview.status_code == 200
    assert legacy_name in overview.text
    assert "Ui Test Glp 1 And Cancer Risk" not in overview.text


def test_duplicate_detects_legacy_store_name_before_creating_new_store(app_client):
    client, stores_root, config_path = app_client
    legacy_name = "UI Test - GLP-1 and Cancer Risk"
    legacy_store = stores_root / legacy_name
    save_state(new_state(str(legacy_store), now="2026-10-14T00:00:00Z"), legacy_store)

    response = client.post("/stores", data={"slug": legacy_name}, follow_redirects=False)

    assert response.status_code == 409
    assert "A project with this name already exists" in response.text
    assert f'href="/store/{legacy_name}">Open “{legacy_name}”' in response.text
    assert not (stores_root / "ui-test-glp-1-and-cancer-risk").exists()


def test_existing_duplicate_projects_are_flagged_and_both_remain_openable(app_client):
    client, stores_root, config_path = app_client
    display_name = "UI Test - GLP-1 and Cancer Risk"
    for store_name in (display_name, "ui-test-glp-1-and-cancer-risk"):
        store = stores_root / store_name
        save_state(new_state(str(store), now="2026-10-14T00:00:00Z",
                             project_name=display_name), store)

    response = client.get("/")

    assert response.status_code == 200
    assert "Some projects have the same name but are stored separately" in response.text
    assert "Name conflict · UI Test - GLP-1 and Cancer Risk" in response.text
    assert "Name conflict · ui-test-glp-1-and-cancer-risk" in response.text


def test_delete_project_requires_exact_name_confirmation(app_client):
    client, stores_root, config_path = app_client
    project_name = "UI Test - GLP-1 and Cancer Risk"
    store = stores_root / "ui-test-glp-1-and-cancer-risk"
    save_state(new_state(str(store), now="2026-10-14T00:00:00Z",
                         project_name=project_name), store)

    mismatch = client.post(
        "/stores/ui-test-glp-1-and-cancer-risk/delete",
        data={"confirm_name": "wrong name"},
        follow_redirects=False,
    )
    assert mismatch.status_code == 400
    assert store.is_dir()

    deleted = client.post(
        "/stores/ui-test-glp-1-and-cancer-risk/delete",
        data={"confirm_name": project_name},
        follow_redirects=False,
    )
    assert deleted.status_code == 303
    assert deleted.headers["location"] == f"/?deleted={quote(project_name)}"
    assert not store.exists()
    assert "Deleted project" in client.get(deleted.headers["location"]).text


def test_delete_project_does_not_follow_symlink_outside_stores_root(app_client, tmp_path):
    client, stores_root, config_path = app_client
    outside = tmp_path / "outside"
    save_state(new_state(str(outside), now="2026-10-14T00:00:00Z",
                         project_name="Outside project"), outside)
    stores_root.mkdir(parents=True, exist_ok=True)
    link = stores_root / "outside-link"
    link.symlink_to(outside, target_is_directory=True)

    response = client.post(
        "/stores/outside-link/delete",
        data={"confirm_name": "Outside project"},
        follow_redirects=False,
    )

    assert response.status_code == 404
    assert outside.is_dir()


def test_duplicate_project_name_is_rejected_with_open_project_link(app_client):
    client, stores_root, config_path = app_client
    first = client.post("/stores", data={"project_name": "Cancer outcomes", "query": "first"},
                        follow_redirects=False)
    second = client.post("/stores", data={"project_name": "Cancer outcomes", "query": "second"},
                         follow_redirects=False)
    assert first.headers["location"] == "/store/cancer-outcomes"
    assert second.status_code == 409
    assert "A project with this name already exists." in second.text
    assert 'href="/store/cancer-outcomes">Open “Cancer outcomes”</a>' in second.text
    assert "project-id-preview" not in second.text
    assert 'value="Cancer outcomes"' in second.text
    first_state = json.loads(
        (stores_root / "cancer-outcomes" / "state.json").read_text(encoding="utf-8"))
    assert first_state["query"] == "first"
    assert not (stores_root / "cancer-outcomes-2").exists()


def test_project_name_is_required_and_query_is_optional(app_client):
    client, stores_root, config_path = app_client
    missing_name = client.post("/stores", data={"project_name": "   "})
    assert missing_name.status_code == 422
    created = client.post("/stores", data={"project_name": "Evidence project"},
                          follow_redirects=False)
    assert created.status_code == 303
    state = json.loads(
        (stores_root / "evidence-project" / "state.json").read_text(encoding="utf-8"))
    assert state["query"] is None


def test_overview_404s_for_unknown_store(app_client):
    client, stores_root, config_path = app_client
    r = client.get("/store/nope")
    assert r.status_code == 404


def test_the_projects_page_links_to_setup(app_client):
    client, _, _ = app_client
    assert 'href="/setup"' in client.get("/").text
