"""The synthesis steps live in one module shared by the command line and the web app."""
import inspect

from living_evidence.tools.schema import cli, steps


def test_the_cli_and_the_web_app_share_one_implementation():
    for name in ("code_step", "label_step", "synthesize_step", "profile_for",
                 "create_dashboard_checkpoint", "StepError"):
        assert hasattr(steps, name), name
    for old in ("_code_step", "_label_step", "_synthesize_step", "_profile_for", "_StepError"):
        assert not hasattr(cli, old), old


def test_the_paid_steps_report_progress():
    for step in (steps.code_step, steps.label_step):
        assert "on_progress" in inspect.signature(step).parameters
