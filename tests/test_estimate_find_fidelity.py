"""What a search would screen and what screening and the fidelity check would cost, before any call."""
import json
from urllib.parse import parse_qs, urlparse

from living_evidence.tools.cost.estimate import estimate_fidelity, estimate_screening
from living_evidence.tools.sources.pubmed import count_pubmed

PRICES = {"judge/a": (1.0, 5.0), "judge/b": (0.5, 3.0), "judge/tie": (3.0, 15.0),
          "fidelity/m": (3.0, 15.0)}
MODELS = {"reviewer_a": "judge/a", "reviewer_b": "judge/b", "tiebreaker": "judge/tie"}


def test_count_pubmed_asks_only_for_the_count():
    asked = []

    def fetch(url):
        asked.append(url)
        return json.dumps({"esearchresult": {"count": "24"}}).encode()

    assert count_pubmed("glp-1 AND fracture", api_key="k", fetch=fetch,
                        mindate="2026-07-01") == 24
    params = parse_qs(urlparse(asked[0]).query)
    assert params["rettype"] == ["count"] and params["term"] == ["glp-1 AND fracture"]
    assert params["mindate"] == ["2026/07/01"] and params["api_key"] == ["k"]


def test_screening_estimate_scales_with_records():
    small = estimate_screening(24, MODELS, PRICES)
    double = estimate_screening(48, MODELS, PRICES)
    assert small["expected"] > 0 and small["high"] == round(small["expected"] * 1.5, 4)
    assert double["expected"] == round(small["expected"] * 2, 4)
    assert small["per_record"] > 0 and small["records"] == 24 and small["basis"]


def test_fidelity_estimate_is_one_call_per_study_and_some_second_calls():
    one = estimate_fidelity(1, "fidelity/m", PRICES)
    six = estimate_fidelity(6, "fidelity/m", PRICES)
    assert 6 <= six["calls"] <= 12 and abs(six["expected"] - one["expected"] * 6) < 0.001


def test_an_unpriced_model_is_reported_not_guessed():
    estimate = estimate_screening(10, {**MODELS, "tiebreaker": "judge/unknown"}, PRICES)
    assert estimate["unpriced_models"] == ["judge/unknown"]
    assert estimate_fidelity(3, "nobody/knows", PRICES)["unpriced_models"] == ["nobody/knows"]
