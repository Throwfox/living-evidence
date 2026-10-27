from living_evidence.webapp.routes import stages
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import new_state


def test_dashboard_generation_failure_is_actionable(tmp_path, monkeypatch):
    captured = {}
    save_state(new_state(str(tmp_path), now="2026-10-27T00:00:00+00:00"), tmp_path)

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
