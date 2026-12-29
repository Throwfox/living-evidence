import json
import shutil

from fastapi.testclient import TestClient
from starlette.requests import Request

from living_evidence.tools.demo import build_demo_store, create_replay_store
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import (
    CanonicalQuestion, Claim, ClaimRelevance, Facet, Finding, QuestionKey,
    Study, StudySystem, VenueType, Verification,
)
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import (
    Checkpoint, PhaseState, PhaseStatus, Picos, Protocol, new_state, set_protocol,
)
from living_evidence.webapp.app import create_app
from living_evidence.webapp.routes import overview, stages


def test_full_demo_builds_every_stage_without_external_services(tmp_path):
    store = tmp_path / "demo"
    result = build_demo_store(
        store,
        project_name="Living Evidence Full Demo",
        now="2026-10-27T12:00:00+00:00",
    )

    state = load_state(store)
    assert state.demo_mode is True
    assert all(state.phases[name].status.value == "done" for name in (
        "find", "digest", "judge", "gate", "extract", "normalize",
        "aggregate", "mismatch", "fidelity",
    ))
    assert state.dashboard_protocol_version == state.protocol.version
    assert result["external_requests"] == result["model_calls"] == 0
    assert result["studies"] == 4
    assert result["claims"] == 6
    assert result["questions"] >= 3
    assert (store / "dashboard.html").is_file()
    assert (store / "normalization-completion.json").is_file()
    assert (store / "mismatch" / "map.json").is_file()
    assert (store / "fidelity" / "map.json").is_file()
    manifest = json.loads((store / "demo-manifest.json").read_text(encoding="utf-8"))
    assert manifest["external_requests"] == 0
    assert manifest["model_calls"] == 0
    assert len(state.checkpoints) == 7


def _real_source(stores_root):
    source = stores_root / "glp1-cancer-imported"
    for name in ("studies", "claims", "curated_claims", "claim_families", "estimands", "canonical_question",
                 "mismatch", "fidelity", "_rejected", "_queue"):
        (source / name).mkdir(parents=True)
    write_node(Study(
        study_id="s_real_1", venue_type=VenueType.peer_reviewed_journal,
        study_type="primary", study_system=StudySystem.human,
        title="Real GLP-1 cancer cohort", identifiers={"pmid": "12345678"},
        body="Published abstract from a real study.", claims=["c_real_1"],
    ), source / "studies" / "s_real_1.json")
    write_node(Claim(
        claim_id="c_real_1", study_id="s_real_1", frame="PICO+estimand",
        population=Facet(label="Adults with type 2 diabetes", code="t2d"),
        intervention=Facet(label="GLP-1 receptor agonist", code="glp1-ra"),
        comparator=Facet(label="Active comparator", code="active-comparator"),
        outcome=Facet(label="Cancer incidence", code="cancer-incidence", is_primary=True),
        finding=Finding(effect="HR", value=0.8, ci=[0.7, 0.9], direction="decrease"),
        relevance=ClaimRelevance(disposition="protocol_specific"),
        extraction_check=Verification(status="verified", cause="supported"),
        code_status="validated",
    ), source / "claims" / "c_real_1.json")
    shutil.copy2(source / "claims" / "c_real_1.json",
                 source / "curated_claims" / "c_real_1.json")
    write_node(CanonicalQuestion(
        question_id="q_real_1",
        key=QuestionKey(population="t2d", intervention="glp1-ra",
                        comparator="active-comparator", outcome="cancer-incidence",
                        study_system=StudySystem.human),
        label="GLP-1 RA and cancer incidence", status="validated",
        answered_by=["c_real_1"],
    ), source / "canonical_question" / "q_real_1.json")
    (source / "mismatch" / "map.json").write_text(
        json.dumps({"pairs": [], "clusters": [], "excluded_questions": []}), encoding="utf-8")
    (source / "fidelity" / "map.json").write_text(
        json.dumps({"studies": [{"study_id": "s_real_1", "verdict": "supported"}]}),
        encoding="utf-8")
    (source / "normalization-completion.json").write_text(json.dumps({
        "technical_completion": {"passed": True},
        "synthesis_readiness": {"passed": True},
        "completion_gate": {"passed": True, "reasons": []},
    }), encoding="utf-8")
    (source / "dashboard.html").write_text(
        "<html><title>Real evidence dashboard</title><body>Real result</body></html>",
        encoding="utf-8")
    now = "2026-10-27T11:00:00+00:00"
    state = new_state(str(source), now=now, query="GLP-1 cancer",
                      project_name="GLP-1 Cancer Real Project")
    set_protocol(state, Protocol(
        research_question="How is GLP-1 RA use associated with cancer incidence?",
        picos=Picos(population="Adults with type 2 diabetes",
                    intervention="GLP-1 receptor agonists",
                    comparator="Active comparators", outcome="Cancer incidence",
                    study_design="Observational cohort"),
        scope_string="Real-world GLP-1 receptor agonist and cancer studies.",
    ), now)
    for phase in ("find", "digest", "judge", "gate", "extract", "normalize",
                  "aggregate", "mismatch", "fidelity"):
        state.phases[phase] = PhaseState(status=PhaseStatus.done, last_run=now)
    state.phases["gate"].counts = {"accepted": 1, "queued": 0, "rejected": 0}
    state.phases["extract"].counts = {"studies_extracted": 1, "claims": 1}
    state.phases["normalize"].counts = {"claims_coded": 1, "fields_coded": 4,
                                         "completion_gate_passed": True}
    state.phases["aggregate"].counts = {"questions": 1}
    state.phases["mismatch"].counts = {"pairs": 0, "clusters": 0}
    state.phases["fidelity"].counts = {"studies": 1, "supported": 1}
    state.checkpoints = [
        Checkpoint(phase="find", version=1, timestamp=now,
                   config={"retmax": 25, "focus": ""}),
        Checkpoint(phase="extract", version=1, timestamp=now, config={}),
        Checkpoint(phase="normalize", version=1, timestamp=now,
                   config={"bioportal_first": True}),
        Checkpoint(phase="canonicalize", version=1, timestamp=now,
                   config={"roles": "all", "hierarchical": False,
                           "allow_incomplete": False}),
        Checkpoint(phase="mismatch", version=1, timestamp=now,
                   config={"threshold": 0.25, "mode": "cluster"}),
        Checkpoint(phase="fidelity", version=1, timestamp=now, config={}),
    ]
    state.active_checkpoints = {row.phase: row.version for row in state.checkpoints}
    state.dashboard_protocol_version = state.protocol.version
    save_state(state, source)
    return source


def test_replay_store_starts_with_protocol_and_loads_stages_in_order(tmp_path):
    source = _real_source(tmp_path)
    target = tmp_path / "replay"

    result = create_replay_store(
        source,
        target,
        project_name="Living Evidence Replay Demo",
        now="2026-10-27T12:00:00+00:00",
        source_project="GLP-1 Cancer Real Project",
        source_checkpoint="live-store",
    )

    state = load_state(target)
    assert state.protocol is not None
    assert state.demo_kind == "checkpoint_replay"
    assert state.demo_replay_stage is None
    assert state.phases["find"].status.value == "pending"
    assert not (target / "studies").exists()
    assert not (target / "claims").exists()
    assert not (target / "dashboard.html").exists()
    assert result["external_requests"] == result["model_calls"] == 0


def test_replay_recovers_executable_query_from_checkpoint_project_root(tmp_path):
    source = _real_source(tmp_path / "stores")
    state = load_state(source)
    state.query = "paired-regression-fixed-109"
    save_state(state, source)
    executable_query = "(GLP-1 Receptor Agonists[MeSH Terms]) AND neoplasms[MeSH Terms]"
    (source / "executed-query-reference-only.txt").write_text(
        executable_query + "\n", encoding="utf-8")

    snapshot = source / "_checkpoints" / "fidelity" / "v1"
    snapshot.mkdir(parents=True)
    for name in (
        "studies", "claims", "curated_claims", "claim_families", "estimands",
        "canonical_question", "mismatch", "fidelity", "_rejected", "_queue",
    ):
        shutil.copytree(source / name, snapshot / name)
    for name in ("state.json", "normalization-completion.json", "dashboard.html"):
        shutil.copy2(source / name, snapshot / name)

    target = tmp_path / "replay"
    create_replay_store(
        snapshot, target, project_name="Replay", now="2026-10-27T12:00:00+00:00")

    replay_state = load_state(target)
    assert replay_state.query == executable_query
    manifest = json.loads((target / "demo-manifest.json").read_text(encoding="utf-8"))
    assert manifest["recorded_inputs"]["find"]["query"] == executable_query
    assert manifest["recorded_inputs"]["find"]["input_cohort_id"] == "paired-regression-fixed-109"

    # Existing Replay stores with the earlier placeholder manifest also recover
    # the project-root query when rendering the Find page.
    replay_state.query = "paired-regression-fixed-109"
    save_state(replay_state, target)
    manifest["recorded_inputs"]["find"]["query"] = "paired-regression-fixed-109"
    (target / "demo-manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    displayed = stages._replay_find_inputs(target, replay_state)
    assert displayed["query"] == executable_query
    assert displayed["input_cohort_id"] == "paired-regression-fixed-109"


def test_replay_configuration_guards_and_direct_route_sequence(tmp_path):
    stores_root = tmp_path / "stores"
    stores_root.mkdir()
    source = _real_source(stores_root)
    target = stores_root / "replay"
    create_replay_store(
        source, target, project_name="Replay", now="2026-10-27T12:00:00+00:00")
    app = create_app(
        stores_root=str(stores_root), config_path=str(tmp_path / "config.json"),
        bundles_root=str(tmp_path / "bundles"), auth_enabled=False)

    def request(path: str, method: str = "POST") -> Request:
        scope = {
            "type": "http", "http_version": "1.1", "scheme": "http",
            "method": method, "path": path, "raw_path": path.encode(),
            "query_string": b"", "headers": [], "client": ("test", 1),
            "server": ("test", 80), "app": app,
        }
        return Request(scope)

    overview_html = overview.overview(
        request("/store/replay", "GET"), "replay").body.decode("utf-8")
    for number, label in (
        ("1", "Protocol"), ("2", "Find &amp; screen"), ("3", "Full text"), ("4", "Extract"),
        ("5", "Completeness check"), ("6", "Standardize terms"), ("7", "Classify estimates"),
        ("8", "Group by question"), ("9", "Dashboard"),
    ):
        assert f'<span class="ic">{number}</span>{label}' in overview_html

    warning = stages.find_run(
        request("/store/replay/find"), "replay", query="changed query",
        retmax=25, focus="", mode="live")
    assert "different search query" in warning.body.decode("utf-8")
    assert load_state(target).demo_replay_stage is None

    stages.find_run(
        request("/store/replay/find"), "replay", query="GLP-1 cancer",
        retmax=25, focus="", mode="live")
    before_extract = stages.extract_page(
        request("/store/replay/extract", "GET"), "replay").body.decode("utf-8")
    assert "Accepted studies: 1." in before_extract
    assert "Use Run extract to load the saved claims." in before_extract
    assert "Extraction readiness" in before_extract
    assert not list((target / "curated_claims").glob("*.json"))
    assert "Real GLP-1 cancer cohort" not in before_extract
    stages.extract_run(request("/store/replay/extract"), "replay")
    after_extract = stages.extract_page(
        request("/store/replay/extract", "GET"), "replay").body.decode("utf-8")
    assert "Real GLP-1 cancer cohort" in after_extract
    assert "1 / 1" in after_extract
    assert read_node(target / "curated_claims" / "c_real_1.json").outcome.code is None

    stages.fidelity_run(request("/store/replay/fidelity"), "replay")
    assert load_state(target).demo_replay_stage == "fidelity"

    warning = stages.normalize_run(
        request("/store/replay/normalize"), "replay", bioportal=False)
    assert "Recorded BioPortal setting" in warning.body.decode("utf-8")
    assert load_state(target).demo_replay_stage == "fidelity"
    stages.normalize_run(
        request("/store/replay/normalize"), "replay", bioportal=True)
    assert read_node(target / "curated_claims" / "c_real_1.json").outcome.code == "cancer-incidence"

    warning = stages.canonicalize_run(
        request("/store/replay/canonicalize"), "replay", hierarchical=True,
        roles="", allow_incomplete=False, override_reason="")
    assert "hierarchical-rollup setting" in warning.body.decode("utf-8")
    assert load_state(target).demo_replay_stage == "normalize"
    stages.canonicalize_run(
        request("/store/replay/canonicalize"), "replay", hierarchical=False,
        roles="", allow_incomplete=False, override_reason="")

    warning = stages.mismatch_run(
        request("/store/replay/mismatch"), "replay", threshold=0.5,
        mode="cluster", picos_population=[], picos_intervention=[],
        picos_comparator=[], picos_outcome=[])
    assert "cluster threshold" in warning.body.decode("utf-8")
    assert load_state(target).demo_replay_stage == "canonicalize"
    stages.mismatch_run(
        request("/store/replay/mismatch"), "replay", threshold=0.25,
        mode="cluster", picos_population=[], picos_intervention=[],
        picos_comparator=[], picos_outcome=[])
    stages.dashboard_run(request("/store/replay/dashboard"), "replay")
    assert load_state(target).demo_replay_stage == "dashboard"


def test_full_demo_route_replays_real_data_one_stage_at_a_time(tmp_path):
    stores_root = tmp_path / "stores"
    stores_root.mkdir()
    _real_source(stores_root)
    client = TestClient(create_app(
        stores_root=str(stores_root),
        config_path=str(tmp_path / "config.json"),
        bundles_root=str(tmp_path / "bundles"),
    ))

    response = client.post("/demo", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"].startswith("/store/living-evidence-replay-")
    slug = response.headers["location"].split("/store/", 1)[1].split("?", 1)[0]
    store = stores_root / slug
    assert not (store / "dashboard.html").exists()
    assert not (store / "studies").exists()

    overview = client.get(response.headers["location"])
    assert overview.status_code == 200
    assert "DEMO · REAL CHECKPOINT REPLAY" in overview.text
    assert "Protocol only" in overview.text

    out_of_order = client.post(f"/store/{slug}/extract")
    assert out_of_order.status_code == 409

    find = client.post(f"/store/{slug}/find", data={"query": "GLP-1 cancer"})
    assert find.status_code == 200
    assert "1 accepted" in find.text
    assert (store / "studies").is_dir()
    assert not (store / "claims").exists()

    assert client.post(f"/store/{slug}/extract").status_code == 200
    assert (store / "claims").is_dir()
    assert (store / "fidelity" / "map.json").is_file()
    assert load_state(store).demo_replay_stage == "fidelity"
    extracted_claim = read_node(store / "claims" / "c_real_1.json")
    assert extracted_claim.outcome.code is None
    normalize_before_fidelity = client.post(f"/store/{slug}/normalize")
    assert normalize_before_fidelity.status_code == 200
    assert "Recorded BioPortal setting" in normalize_before_fidelity.text
    assert client.post(f"/store/{slug}/fidelity").status_code == 200
    normalize_mismatch = client.post(f"/store/{slug}/normalize")
    assert normalize_mismatch.status_code == 200
    assert "Recorded BioPortal setting" in normalize_mismatch.text
    assert load_state(store).demo_replay_stage == "fidelity"
    assert client.post(f"/store/{slug}/normalize", data={"bioportal": "true"}).status_code == 200
    assert (store / "normalization-completion.json").is_file()
    normalized_claim = read_node(store / "claims" / "c_real_1.json")
    assert normalized_claim.outcome.code == "cancer-incidence"
    canonical_mismatch = client.post(
        f"/store/{slug}/canonicalize", data={"hierarchical": "true"})
    assert canonical_mismatch.status_code == 200
    assert "hierarchical-rollup setting" in canonical_mismatch.text
    assert load_state(store).demo_replay_stage == "normalize"
    assert client.post(f"/store/{slug}/canonicalize").status_code == 200
    assert (store / "canonical_question").is_dir()
    mismatch_warning = client.post(
        f"/store/{slug}/mismatch", data={"threshold": "0.5", "mode": "cluster"})
    assert mismatch_warning.status_code == 200
    assert "cluster threshold" in mismatch_warning.text
    assert load_state(store).demo_replay_stage == "canonicalize"
    assert client.post(
        f"/store/{slug}/mismatch", data={"threshold": "0.25", "mode": "cluster"}
    ).status_code == 200
    assert (store / "mismatch" / "map.json").is_file()
    assert client.post(f"/store/{slug}/dashboard").status_code == 200
    assert (store / "dashboard.html").is_file()

    state = load_state(store)
    assert state.demo_replay_stage == "dashboard"
    manifest = json.loads((store / "demo-manifest.json").read_text(encoding="utf-8"))
    assert manifest["real_project_data"] is True
    assert manifest["completed_stages"][-1] == "dashboard"
    assert manifest["external_requests"] == manifest["model_calls"] == 0

    dashboard = client.get(f"/store/{slug}/dashboard")
    assert dashboard.status_code == 200
    assert "Open evidence view in a new tab" in dashboard.text

    home = client.get("/")
    assert "DEMO · REAL REPLAY" in home.text
