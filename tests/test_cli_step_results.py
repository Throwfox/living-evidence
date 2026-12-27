"""The same results and screening changes from the command line."""
import json

from living_evidence.tools.schema.cli import main
from living_evidence.tools.review.screening import load_hand_counts, load_screening
from tests.test_screening_results import store  # noqa: F401


def _run(capsys, *argv):
    code = main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def test_results_of_each_step(store, capsys):  # noqa: F811
    for step, key in (("find", "records"), ("extract", "studies"), ("standardize-terms", "terms"),
                      ("classify-estimates", "estimates")):
        code, found = _run(capsys, "results", step, "--store", str(store))
        assert code == 0 and key in found
    _, found = _run(capsys, "results", "label", "--store", str(store), "--needs-look")
    assert found["estimates"] and all(r["needs_look"] for r in found["estimates"])


def test_screening_decisions_and_counts(store, capsys):  # noqa: F811
    assert _run(capsys, "screening", "--store", str(store), "--exclude", "s_1", "--note", "x")[0] == 0
    assert load_screening(store)["pmid:1"]["note"] == "x"
    assert _run(capsys, "screening", "--store", str(store), "--undo", "s_1")[0] == 0
    code, said = _run(capsys, "screening", "--store", str(store), "--exclude", "s_9")
    assert code == 1 and "s_9" in said["error"]
    assert _run(capsys, "screening", "--store", str(store), "--counts", "371", "109", "262")[0] == 0
    assert load_hand_counts(store)["excluded"] == 262
    code, found = _run(capsys, "screening", "--store", str(store))
    assert code == 0 and "371 (entered by hand)" in found["text"]
