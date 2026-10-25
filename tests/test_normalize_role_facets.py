from living_evidence.tools.state.io import load_state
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
