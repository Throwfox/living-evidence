"""Protocol phase v2: the webapp embeds literature-search's fillable form
(via its iframe shell) instead of running its own AI-assisted wizard, then
accepts the browser-exported protocol.json (+ optional query-drafts.json)
back on save. literature_search_home is pointed at the real skill in this
repo -- protocol-ui/protocol-save are pure-stdlib and fully offline, so this
exercises the real subprocess end to end, the same way test_cite_gate_launcher.py
does for the citation gate."""
import json
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_LIT_SEARCH_HOME = _REPO_ROOT / "skills" / "literature-search"

LIT_SEARCH_PROTOCOL_JSON = {
    "research_objective": "Does drug X affect outcome Y?",
    "population": "adults with condition Z",
    "intervention": "drug X",
    "comparator": "placebo",
    "outcome": "outcome Y",
    "study_design": "RCT",
    "study_year_period": "2022-2026",
    "study_type": "observational cohort",
    "inclusion": ["real rule 1", "real rule 2"],
    "exclusion": ["real exclusion 1"],
    "scope_string": "the real scope paragraph",
}

QUERIES_JSON = {
    "slug": "demo",
    "queries_by_source": {
        "pubmed": [{"round": 1, "style": "draft", "text": '("drug X") AND ("outcome Y")'}],
        "embase": [{"round": 1, "style": "draft", "text": "'drug x':ab,ti"}],
    },
}


def _configure(config_path):
    config_path.write_text(json.dumps({"literature_search_home": str(_LIT_SEARCH_HOME)}),
                            encoding="utf-8")


def test_protocol_page_404s_for_unknown_store(app_client):
    client, stores_root, config_path = app_client
    _configure(config_path)
    r = client.get("/store/nope/protocol")
    assert r.status_code == 404


def test_protocol_page_400s_when_literature_search_home_not_configured(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    r = client.get("/store/demo/protocol")
    assert r.status_code == 400


def test_protocol_page_embeds_search_shell_iframe(app_client):
    client, stores_root, config_path = app_client
    _configure(config_path)
    client.post("/stores", data={"slug": "demo"})

    r = client.get("/store/demo/protocol")
    assert r.status_code == 200
    assert '/store/demo/files/search-demo.html' in r.text
    assert (stores_root / "demo" / "protocol-demo.html").exists()
    assert (stores_root / "demo" / "search-demo.html").exists()


def test_protocol_page_wires_postmessage_listener_to_ai_assist_endpoints(app_client):
    client, stores_root, config_path = app_client
    _configure(config_path)
    client.post("/stores", data={"slug": "demo"})

    r = client.get("/store/demo/protocol")
    assert "window.addEventListener('message'" in r.text
    assert "'/protocol/narrow'" in r.text
    assert "'/protocol/draft-picos'" in r.text
    assert "'/protocol/draft-criteria'" in r.text
    assert "'/protocol/draft-queries'" in r.text
    assert "literature-search:save" in r.text
    assert "/protocol/save'" in r.text
    assert 'var slug = "demo"' in r.text


def test_protocol_page_no_longer_has_a_manual_upload_form(app_client):
    client, stores_root, config_path = app_client
    _configure(config_path)
    client.post("/stores", data={"slug": "demo"})

    r = client.get("/store/demo/protocol")
    assert 'type="file"' not in r.text
    assert "enctype" not in r.text


def test_protocol_page_prefills_from_existing_protocol(app_client):
    from living_evidence.tools.state.io import load_state, save_state
    from living_evidence.tools.state.ledger import Picos, Protocol, set_protocol

    client, stores_root, config_path = app_client
    _configure(config_path)
    client.post("/stores", data={"slug": "demo"})
    store = stores_root / "demo"
    state = load_state(store)
    set_protocol(state, Protocol(
        research_question="Existing research question?",
        picos=Picos(population="existing pop"), scope_string="existing scope",
    ), now="2026-08-06T00:00:00+00:00")
    save_state(state, store)

    client.get("/store/demo/protocol?edit=1")
    html = (store / "protocol-demo.html").read_text(encoding="utf-8")
    assert "Existing research question?" in html
    assert "existing pop" in html


def test_save_persists_protocol_and_redirects(app_client):
    client, stores_root, config_path = app_client
    _configure(config_path)
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol/save",
                     files={"protocol_file": ("protocol-demo.json",
                                              json.dumps(LIT_SEARCH_PROTOCOL_JSON), "application/json")},
                     follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/store/demo"

    state = json.loads((stores_root / "demo" / "state.json").read_text(encoding="utf-8"))
    assert state["protocol"]["research_question"] == "Does drug X affect outcome Y?"
    assert state["protocol"]["picos"]["population"] == "adults with condition Z"
    assert state["protocol"]["inclusion"] == ["real rule 1", "real rule 2"]
    assert state["protocol"]["exclusion"] == ["real exclusion 1"]
    assert state["protocol"]["scope_string"] == "the real scope paragraph"


def test_save_with_queries_file_sets_state_query_from_pubmed_draft(app_client):
    client, stores_root, config_path = app_client
    _configure(config_path)
    client.post("/stores", data={"slug": "demo"})

    client.post("/store/demo/protocol/save",
                files={"protocol_file": ("protocol-demo.json",
                                         json.dumps(LIT_SEARCH_PROTOCOL_JSON), "application/json"),
                       "queries_file": ("queries-demo.json", json.dumps(QUERIES_JSON), "application/json")})

    state = json.loads((stores_root / "demo" / "state.json").read_text(encoding="utf-8"))
    assert state["query"] == '("drug X") AND ("outcome Y")'


def test_save_without_queries_file_leaves_query_unset(app_client):
    client, stores_root, config_path = app_client
    _configure(config_path)
    client.post("/stores", data={"slug": "demo"})

    client.post("/store/demo/protocol/save",
                files={"protocol_file": ("protocol-demo.json",
                                         json.dumps(LIT_SEARCH_PROTOCOL_JSON), "application/json")})

    state = json.loads((stores_root / "demo" / "state.json").read_text(encoding="utf-8"))
    assert state.get("query") is None


def test_save_missing_protocol_file_400s(app_client):
    client, stores_root, config_path = app_client
    _configure(config_path)
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol/save", data={})
    assert r.status_code == 400


def test_save_400s_when_literature_search_home_not_configured(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol/save",
                     files={"protocol_file": ("protocol-demo.json",
                                              json.dumps(LIT_SEARCH_PROTOCOL_JSON), "application/json")})
    assert r.status_code == 400


def test_save_with_queries_file_keeps_every_source_query_for_find(app_client):
    """The form builds a query per source; only PubMed's used to survive the save.
    Every source's query is kept (PubMed's in `query`, the rest in source_queries)."""
    client, stores_root, config_path = app_client
    _configure(config_path)
    client.post("/stores", data={"slug": "demo"})
    queries = {"slug": "demo", "queries_by_source": {
        **QUERIES_JSON["queries_by_source"],
        "wos": [{"round": 1, "style": "draft", "text": 'TS=("drug X")'}],
        "scopus": [{"round": 1, "style": "draft", "text": 'TITLE-ABS-KEY("drug X")'}],
        "medline": [{"round": 1, "style": "draft", "text": '("drug X") AND medline[sb]'}],
    }}

    client.post("/store/demo/protocol/save",
                files={"protocol_file": ("protocol-demo.json",
                                         json.dumps(LIT_SEARCH_PROTOCOL_JSON), "application/json"),
                       "queries_file": ("queries-demo.json", json.dumps(queries), "application/json")})

    state = json.loads((stores_root / "demo" / "state.json").read_text(encoding="utf-8"))
    assert state["query"] == '("drug X") AND ("outcome Y")'
    assert state["source_queries"] == {"medline": '("drug X") AND medline[sb]', "embase": "'drug x':ab,ti",
                                       "wos": 'TS=("drug X")', "scopus": 'TITLE-ABS-KEY("drug X")'}
