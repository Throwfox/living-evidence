import json
from pathlib import Path
from living_evidence.tools.schema.models import (
    Study, Claim, Facet, CanonicalQuestion, QuestionKey, StudySystem, VenueType)
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.dashboard.build import assemble_payload, build_dashboard


def _store(tmp_path):
    for d in ("studies", "claims", "canonical_question", "mismatch", "fidelity"):
        (tmp_path / d).mkdir(parents=True)
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     title="Real Title", study_type="primary"),
               tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="glp1", code="glp1-ra"),
                     outcome=Facet(label="cancer", code="cancer"),
                     population=Facet(label="adults", code="adults")),
               tmp_path / "claims" / "c_1.json")
    write_node(CanonicalQuestion(question_id="q_1", label="GLP-1 vs cancer",
                                 key=QuestionKey(population="adults", intervention="glp1-ra",
                                                 outcome="cancer", study_system=StudySystem.human),
                                 status="provisional", answered_by=["c_1"]),
               tmp_path / "canonical_question" / "q_1.json")
    (tmp_path / "mismatch" / "map.json").write_text(json.dumps(
        {"pairs": [], "clusters": [{"cluster_id": 0, "question_ids": ["q_1"], "size": 1,
                                    "comparison": [{"claim_id": "c_1", "study_id": "s_1",
                                                    "study_title": None, "question_id": "q_1",
                                                    "study_type": None, "effect": "HR",
                                                    "value": 0.8, "ci": [0.7, 0.95],
                                                    "direction": "lower", "code_status": "provisional"}],
                                    "agreement": {"verdict": "concordant",
                                                  "directions": {}, "n_studies": 1, "n_claims": 1}}],
         "threshold": 0.25, "eligible_questions": 1,
         "excluded_questions": [{"question_id": "q_excluded", "reasons": ["provisional code"]}]}))
    (tmp_path / "fidelity" / "map.json").write_text(json.dumps(
        {"studies": [{"study_id": "s_1", "title": "Real Title", "verdict": "overclaim",
                      "headline_claims": []}], "counts": {"overclaim": 1}}))
    return tmp_path


def test_assemble_resolves_null_titles_via_store(tmp_path):
    store = _store(tmp_path)
    p = assemble_payload(store)
    assert p["study_labels"]["s_1"] == "Real Title"
    assert p["present"]["mismatch"]
    assert "fidelity" not in p["present"]
    assert "fidelity" not in p
    assert p["questions"][0]["label"] == "GLP-1 vs cancer"
    assert p["questions"][0]["n_claims"] == 1
    assert p["counts"]["eligible_questions"] == 1
    assert p["counts"]["excluded_questions"] == 1


def test_empty_comparison_clusters_are_reported_separately(tmp_path):
    store = _store(tmp_path)
    path = store / "mismatch" / "map.json"
    mismatch = json.loads(path.read_text(encoding="utf-8"))
    mismatch["clusters"].append({
        "cluster_id": 1, "question_ids": ["q_empty"], "size": 1,
        "comparison": [],
        "agreement": {"verdict": "concordant", "directions": {},
                      "n_studies": 0, "n_claims": 0},
    })
    mismatch["eligible_questions"] = 2
    path.write_text(json.dumps(mismatch), encoding="utf-8")

    payload = assemble_payload(store)
    assert payload["counts"]["eligible_questions"] == 2
    assert payload["counts"]["clusters"] == 1
    assert payload["counts"]["empty_comparison_clusters"] == 1


def test_headline_join_flags_overclaim_on_concordant(tmp_path):
    store = _store(tmp_path)        # cluster s_1 concordant; fidelity s_1 = overclaim
    p = assemble_payload(store)
    cl = p["mismatch"]["clusters"][0]
    assert cl["headline"]["by_study"]["s_1"] == "overclaim"
    assert cl["headline"]["overclaim_on_concordant"] is True
    assert "s_1" in cl["headline"]["concern_studies"]


def test_headline_join_divergent_and_failsoft(tmp_path):
    import json as _json
    from living_evidence.tools.dashboard.build import _join_headlines
    # two studies, same cluster, different headline verdicts -> divergent
    mm = {"clusters": [{"cluster_id": 0, "comparison": [
        {"study_id": "s_1"}, {"study_id": "s_2"}], "agreement": {"verdict": "mixed"}}]}
    fid = {"studies": [{"study_id": "s_1", "verdict": "supported"},
                       {"study_id": "s_2", "verdict": "overclaim"}]}
    _join_headlines(mm, fid)
    hl = mm["clusters"][0]["headline"]
    assert hl["divergent"] is True
    assert hl["overclaim_on_concordant"] is False        # agreement is mixed, not concordant
    # fail-soft: empty fidelity -> no headline block added, no crash
    mm2 = {"clusters": [{"cluster_id": 0, "comparison": [{"study_id": "s_1"}]}]}
    _join_headlines(mm2, {"studies": []})
    assert "headline" not in mm2["clusters"][0]


def test_build_writes_self_contained_html(tmp_path):
    store = _store(tmp_path)
    res = build_dashboard(store)
    html = Path(res["path"]).read_text(encoding="utf-8")
    assert Path(res["path"]).name == "dashboard.html"
    assert "GLP-1 vs cancer" in html
    assert "http://" not in html and "https://" not in html
    assert res["counts"]["questions"] == 1
    assert "--bg:#F7F7F4" in html
    assert "Evidence Dashboard" in html
    assert "formally eligible questions contribute to clusters" in html
    # No synthesis in this store: the older tabs, without the hidden distance tab.
    assert res["tabs"] == ["overview", "comparisons", "questions"]


def test_build_escapes_script_break_out(tmp_path):
    # a study title containing </script> must NOT break out of the JSON data island
    for d in ("studies", "claims", "canonical_question"):
        (tmp_path / d).mkdir(parents=True)
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     title="Bad </script><script>alert(1)</script> Title"),
               tmp_path / "studies" / "s_1.json")
    res = build_dashboard(tmp_path)
    html = Path(res["path"]).read_text(encoding="utf-8")
    # the raw breakout sequence is escaped; only the harmless escaped form survives
    assert "</script><script>alert(1)" not in html
    assert "<\\/script>" in html


def test_build_failsoft_when_artifacts_missing(tmp_path):
    for d in ("studies", "claims", "canonical_question"):
        (tmp_path / d).mkdir(parents=True)
    res = build_dashboard(tmp_path)        # no mismatch/ or fidelity/ dirs
    html = Path(res["path"]).read_text(encoding="utf-8")
    assert "dashboard.html" in res["path"]
    data = json.loads(html.split("__DATA_START__-->")[1].split("<!--__DATA_END__")[0])
    assert data["present"]["mismatch"] is False
    assert "fidelity" not in data["present"]
