from tests.webapp.conftest import seed_store


def test_claim_view_granularity_switch_is_read_only(app_client):
    client, stores_root, _ = app_client
    store = stores_root / "demo"
    seed_store(store)
    before = (store / "claims" / "c_1.json").read_bytes()
    contrast = client.get("/store/demo/api/claims-view",
                          params={"granularity": "contrast_specific"})
    family = client.get("/store/demo/api/claims-view",
                        params={"granularity": "outcome_population"})
    assert contrast.status_code == family.status_code == 200
    assert contrast.json()["items"][0]["estimate_id"].startswith("ce_")
    assert family.json()["items"][0]["result_bearing"] is False
    assert family.json()["items"][0]["child_count"] == 1
    assert (store / "claims" / "c_1.json").read_bytes() == before


def test_claim_view_rejects_unknown_granularity(app_client):
    client, stores_root, _ = app_client
    seed_store(stores_root / "demo")
    assert client.get("/store/demo/api/claims-view",
                      params={"granularity": "unsafe_merge"}).status_code == 422
