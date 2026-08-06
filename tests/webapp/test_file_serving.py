"""The store's generated-file route serves pre-existing self-contained
artifacts (dashboard.html, review-*.html) straight off disk. This covers the
two literature-search-generated artifacts it must also allowlist:
protocol-<slug>.html (the fillable form) and search-<slug>.html (its branded
iframe shell) -- both landed directly in the store dir by the Protocol
phase's `GET /store/{slug}/protocol`."""


def test_serves_protocol_html_for_the_stores_own_slug(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    (stores_root / "demo" / "protocol-demo.html").write_text("<html>form</html>", encoding="utf-8")

    r = client.get("/store/demo/files/protocol-demo.html")
    assert r.status_code == 200
    assert "form" in r.text


def test_serves_search_shell_html_for_the_stores_own_slug(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    (stores_root / "demo" / "search-demo.html").write_text("<html>shell</html>", encoding="utf-8")

    r = client.get("/store/demo/files/search-demo.html")
    assert r.status_code == 200
    assert "shell" in r.text


def test_rejects_protocol_html_for_a_different_slug(app_client):
    """Not just any protocol-*.html -- only this store's own slug, matching
    how review-*.html is scoped by directory rather than by name."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    (stores_root / "demo" / "protocol-other.html").write_text("<html>form</html>", encoding="utf-8")

    r = client.get("/store/demo/files/protocol-other.html")
    assert r.status_code == 404


def test_missing_generated_file_404s(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})

    r = client.get("/store/demo/files/protocol-demo.html")
    assert r.status_code == 404
