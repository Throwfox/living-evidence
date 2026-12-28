from pathlib import Path
import tomllib


def test_generated_html_templates_are_in_wheel_package_data():
    pyproject = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    package_data = pyproject["tool"]["setuptools"]["package-data"]

    assert "template.html" in package_data["living_evidence.tools.review"]
    assert "template.html" in package_data["living_evidence.tools.dashboard"]
    assert "site/*.json" in package_data["living_evidence.tools.dashboard"]          # the tours' text
