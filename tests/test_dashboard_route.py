from living_evidence.webapp.routes import stages


def test_dashboard_generation_failure_is_actionable(tmp_path, monkeypatch):
    captured = {}

    monkeypatch.setattr(stages, "_store_dir", lambda *_args: tmp_path)
    monkeypatch.setattr(
        stages, "_run_dashboard",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            FileNotFoundError("dashboard template is missing")),
    )

    def fake_render(_request, _slug, _active, _template, context):
        captured.update(context)
        return context

    monkeypatch.setattr(stages, "_render", fake_render)

    response = stages.dashboard_run(object(), "demo")

    assert response["result"] is None
    assert response["has_dashboard"] is False
    assert response["warning"] == (
        "Dashboard generation failed: dashboard template is missing")
    assert captured == response
