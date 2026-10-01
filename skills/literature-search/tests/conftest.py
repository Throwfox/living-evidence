def pytest_configure(config):
    config.addinivalue_line(
        "markers", "smoke: tests that touch the real network; auto-skip when credentials are absent"
    )
