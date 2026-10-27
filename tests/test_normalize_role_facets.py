from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import CountSet, Estimand, EvidenceSpan, RWEMethods
from living_evidence.tools.state.io import load_state
from living_evidence.tools.state.ledger import PhaseState, PhaseStatus
from living_evidence.webapp.routes.stages import _normalize_inventory, _page
from tests.webapp.conftest import seed_store


def test_normalize_inventory_role_facets_count_and_filter(tmp_path):
    store = tmp_path / "demo"
    seed_store(store)
    state = load_state(store)

    all_rows = _normalize_inventory(
        store, state, q="", status="all", page=1, page_size=25,
        slug="demo")
    counts = {option["value"]: option["count"]
              for option in all_rows["role_options"]}
    assert counts == {
        "primary": 0, "secondary": 1, "subgroup": 0, "sensitivity": 0}
    assert all_rows["page_data"]["total"] == 1
    assert all_rows["page_data"]["items"][0]["claim_role"] == "secondary"

    primary_only = _normalize_inventory(
        store, state, q="", status="all", page=1, page_size=25,
        slug="demo", roles=["primary"], role_filter=True)
    assert primary_only["page_data"]["total"] == 0
    assert primary_only["selected_roles"] == ["primary"]

    secondary_only = _normalize_inventory(
        store, state, q="", status="all", page=1, page_size=25,
        slug="demo", roles=["secondary"], role_filter=True)
    assert secondary_only["page_data"]["total"] == 1

    paged = _page(list(range(11)), 1, 10, path="/normalize",
                  query={"roles": ["primary", "secondary"], "role_filter": "1"})
    assert "roles=primary&roles=secondary" in paged["next_url"]


def test_normalize_inventory_allows_zero_selected_roles(tmp_path):
    store = tmp_path / "demo"
    seed_store(store)
    inventory = _normalize_inventory(
        store, load_state(store), q="", status="all", page=1, page_size=25,
        slug="demo", roles=[], role_filter=True)
    assert inventory["selected_roles"] == []
    assert inventory["page_data"]["total"] == 0


def test_normalize_inventory_prefers_normalize_metrics_over_imported_phase(
        tmp_path, monkeypatch):
    store = tmp_path / "demo"
    seed_store(store)
    state = load_state(store)
    state.phases["normalize"] = PhaseState(
        status=PhaseStatus.done,
        counts={"claims_coded": 1, "fields_coded": 4, "proposed_new": 2},
    )
    # A final imported Fidelity checkpoint exposes unrelated top-level counts.
    # The normalization summary must still resolve each metric from its phase.
    monkeypatch.setattr(
        "living_evidence.webapp.routes.stages.imported_checkpoint_context",
        lambda _state: {"source_phase": "fidelity", "source_version": 3,
                        "counts": {"studies": 109}},
    )

    inventory = _normalize_inventory(
        store, state, q="", status="all", page=1, page_size=25, slug="demo")

    assert inventory["summary"]["claims_coded"] == 1
    assert inventory["summary"]["fields_coded"] == 4
    assert inventory["summary"]["proposed_new"] == 2


def test_normalize_inventory_searches_source_identifiers_and_codes(tmp_path):
    store = tmp_path / "demo"
    seed_store(store)
    study_path = store / "studies" / "s_1.json"
    study = read_node(study_path)
    study.identifiers = {"pmid": "12345678", "doi": "10.1000/Test.DOI"}
    write_node(study, study_path)
    claim_path = store / "claims" / "c_1.json"
    claim = read_node(claim_path)
    claim.outcome.code = "outcome:body-weight"
    write_node(claim, claim_path)

    state = load_state(store)
    for query in ("12345678", "10.1000/test.doi", "outcome:body-weight"):
        inventory = _normalize_inventory(
            store, state, q=query, status="all", page=1, page_size=25,
            slug="demo")
        assert inventory["page_data"]["total"] == 1
        item = inventory["page_data"]["items"][0]
        assert item["pmid"] == "12345678"
        assert item["doi"] == "10.1000/test.doi"
        assert item["pubmed_url"].endswith("/12345678/")


def test_normalize_inventory_builds_source_grounded_claim_details(tmp_path):
    store = tmp_path / "demo"
    seed_store(store)
    claim_path = store / "claims" / "c_1.json"
    claim = read_node(claim_path)
    claim.intervention.label = "GLP-1RA users"
    claim.comparator = type(claim.intervention)(label="Non-users")
    claim.estimand = Estimand(time_frame="12 months")
    claim.estimate_attributes.analysis_population = "propensity-score matched cohort"
    claim.rwe = RWEMethods(
        follow_up_start="index date", follow_up_exit="12 months",
        confounding_adjustment_method="1:1 propensity-score matching",
        counts=CountSet(n_exposed=120, n_comparator=120, n_events=18),
    )
    claim.finding.effect = "HR"
    claim.finding.value = 0.75
    claim.finding.ci = [0.60, 0.94]
    claim.evidence = [EvidenceSpan(
        field="finding", quote="HR 0.75 (95% CI 0.60–0.94)",
        chunk_id="ch_results", section="Results", document_sha256="a" * 64,
        start_char=120, end_char=148, valid=True,
    )]
    write_node(claim, claim_path)

    item = _normalize_inventory(
        store, load_state(store), q="", status="all", page=1, page_size=25,
        slug="demo")["page_data"]["items"][0]
    details = item["details"]
    assert details["cohort_size"] == "240"
    assert details["case_group"] == "GLP-1RA users (n=120)"
    assert details["control_group"] == "Non-users (n=120)"
    assert details["matched_analysis_cohort_size"] == "240"
    assert details["matched_glp1ra_users"] == "120"
    assert details["matched_non_users"] == "120"
    assert details["follow_up_window"] == "index date → 12 months"
    assert details["follow_up_time"] == "12 months"
    assert details["confounding_control_method"] == "1:1 propensity-score matching"
    assert details["effect_results"].startswith("HR · 0.75 · 95% CI 0.6–0.94")
    assert details["event_rate"] == "18 events recorded; structured rate pending"
    assert details["source_anchor"] == (
        "Finding · Results · ch_results · characters 120–148 · 1 validated anchor")
