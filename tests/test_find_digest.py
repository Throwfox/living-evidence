from living_evidence.tools.sources.records import SourceRecord, TrialRecord
from living_evidence.tools.digest.gate import FakeGate
from living_evidence.tools.pipeline.find_digest import run_find_digest
from living_evidence.tools.schema.mdio import read_md
from living_evidence.tools.schema.validator import validate_file
from living_evidence.tools.find.relevance import FakeJudge, JudgeUnreachable
from living_evidence.tools.schema.models import Relevance
import json


def test_run_writes_studies_trials_and_queue(tmp_path):
    records = [
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="40000001", doi="10.1/x", title="A", year=2024,
                     abstract="abstract A", nct_refs=["NCT1"]),
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="40000002", doi="10.1/y", title="B", year=2024),  # will be queued
    ]
    trials = [TrialRecord(nct="NCT1", title="A trial", status="COMPLETED",
                          start_year=2021, result_pmids=["40000001"])]
    gate = FakeGate({
        "pmid:40000001": {"status": "verified"},
        "pmid:40000002": {"status": "missing"},
    })
    result = run_find_digest(records, trials, gate=gate, store_dir=tmp_path)

    assert result["accepted"] == 1
    assert result["queued"] == 1
    assert result["total"] == 2
    assert result["trials"] == 1

    studies = list((tmp_path / "studies").glob("s_*.json"))
    queued = list((tmp_path / "_queue").glob("s_*.json"))
    trial_files = list((tmp_path / "trials").glob("t_*.json"))
    assert len(studies) == 1 and len(queued) == 1 and len(trial_files) == 1

    s = read_md(studies[0])
    assert s.verification.status == "verified"
    assert s.lifecycle_status.value == "gated"
    assert s.provenance.retrieval_query is None
    assert s.provenance.retrieval_sources == ["pubmed"]
    assert s.provenance.retrieved_at is not None
    assert s.screening_input["title"] == "A"
    assert s.screening_input["abstract"] == "abstract A"
    assert s.screening_input_sha256
    assert s.screening_run_id == result["run_id"]
    assert "nct" not in s.identifiers
    assert any(r.nct == "NCT1" and r.relation == "reports_results" for r in s.trials)
    assert validate_file(studies[0]) == []

    t = read_md(trial_files[0])
    assert t.nct == "NCT1"
    assert s.study_id in t.studies
    assert validate_file(trial_files[0]) == []

    run_dir = tmp_path / "_audit" / "runs" / result["run_id"]
    retrieval = json.loads((run_dir / "retrieval-ledger.json").read_text())
    screening = json.loads((run_dir / "screening-ledger.json").read_text())
    assert len(retrieval["deduplication"]) == 2
    assert all(x["deduplication_reason"] for x in retrieval["deduplication"])
    assert {x["final_disposition"] for x in screening} == {"accepted", "queued"}
    assert screening[0]["human_input_ref"] == screening[0]["model_input_ref"]
    assert set(screening[0]["input"]) == {"protocol", "search_scope", "title", "abstract"}


def test_run_is_idempotent_same_ids(tmp_path):
    records = [SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                            pmid="1", doi="10.1/x", title="A", year=2024)]
    trials = [TrialRecord(nct="NCT9")]
    gate = FakeGate({"pmid:1": {"status": "verified"}})
    run_find_digest(records, trials, gate=gate, store_dir=tmp_path)
    run_find_digest(records, trials, gate=gate, store_dir=tmp_path)
    assert len(list((tmp_path / "studies").glob("s_*.json"))) == 1
    assert len(list((tmp_path / "trials").glob("t_*.json"))) == 1


def test_irrelevant_study_routed_to_rejected(tmp_path):
    records = [
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="1", doi="10.1/on", title="On topic", year=2024, abstract="a"),
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="2", doi="10.1/off", title="Off topic", year=2024, abstract="b"),
    ]
    gate = FakeGate({"pmid:1": {"status": "verified"}})
    judge = FakeJudge({
        "On topic": Relevance(relevant=True, confidence=0.9, reason="match", judged_against="scope"),
        "Off topic": Relevance(relevant=False, confidence=0.9, reason="unrelated", judged_against="scope"),
    })
    result = run_find_digest(records, [], gate=gate, store_dir=tmp_path,
                             judge=judge, query="glp-1 cancer", scope="scope")

    assert result["accepted"] == 1
    assert result["rejected"] == 1
    assert result["total"] == 2
    assert len(list((tmp_path / "studies").glob("s_*.json"))) == 1
    assert len(list((tmp_path / "_rejected").glob("s_*.json"))) == 1

    rejected = read_md(next((tmp_path / "_rejected").glob("s_*.json")))
    assert rejected.relevance.relevant is False
    assert rejected.relevance.reason == "unrelated"
    assert rejected.verification is None


def test_relevant_study_is_gated_and_stamped(tmp_path):
    records = [SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                            pmid="1", doi="10.1/on", title="On topic", year=2024, abstract="a")]
    gate = FakeGate({"pmid:1": {"status": "verified"}})
    judge = FakeJudge({"On topic": Relevance(relevant=True, confidence=0.9, reason="m", judged_against="s")})
    result = run_find_digest(records, [], gate=gate, store_dir=tmp_path,
                             judge=judge, query="q", scope="s")
    assert result["accepted"] == 1 and result["rejected"] == 0
    s = read_md(next((tmp_path / "studies").glob("s_*.json")))
    assert s.relevance.relevant is True
    assert s.verification.status == "verified"
    assert s.relevance.screening_method == "judge"
    assert s.relevance.screened_at is not None
    assert s.provenance.retrieval_query == "q"


def test_judge_unreachable_fails_open_keeps_study(tmp_path):
    class DownJudge:
        def judge(self, query, scope, title, abstract):
            raise JudgeUnreachable("down")
    records = [SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                            pmid="1", doi="10.1/x", title="Whatever", year=2024, abstract="a")]
    gate = FakeGate({"pmid:1": {"status": "verified"}})
    result = run_find_digest(records, [], gate=gate, store_dir=tmp_path,
                             judge=DownJudge(), query="q", scope="s")
    assert result["accepted"] == 1 and result["rejected"] == 0
    s = read_md(next((tmp_path / "studies").glob("s_*.json")))
    assert s.relevance is not None
    assert s.relevance.relevant is None          # unjudged
    assert s.relevance.screening_method == "judge_unreachable"
    assert s.verification.status == "verified"


def test_no_judge_keeps_current_behavior(tmp_path):
    records = [SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                            pmid="1", doi="10.1/x", title="T", year=2024, abstract="a")]
    gate = FakeGate({"pmid:1": {"status": "verified"}})
    result = run_find_digest(records, [], gate=gate, store_dir=tmp_path)  # no judge
    assert result["accepted"] == 1
    assert result["rejected"] == 0
    assert len(list((tmp_path / "_rejected").glob("s_*.json"))) == 0
    s = read_md(next((tmp_path / "studies").glob("s_*.json")))
    assert s.relevance is None  # not judged


def test_reclassification_removes_stale_bucket_copy(tmp_path):
    # A study queued on run 1 (gate "missing") must not linger in _queue/ after
    # run 2 reclassifies it as accepted (gate "verified"). Same for any cross-
    # bucket move. Guards the find_digest._place cleanup.
    rec = [SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                        pmid="40000003", doi="10.1/z", title="Z", year=2024,
                        abstract="abstract Z")]

    # Run 1: queued.
    r1 = run_find_digest(rec, [], gate=FakeGate({"pmid:40000003": {"status": "missing"}}),
                         store_dir=tmp_path)
    assert r1["queued"] == 1
    assert len(list((tmp_path / "_queue").glob("s_*.json"))) == 1
    assert len(list((tmp_path / "studies").glob("s_*.json"))) == 0

    # Run 2: now verified -> accepted, and the stale _queue copy is gone.
    r2 = run_find_digest(rec, [], gate=FakeGate({"pmid:40000003": {"status": "verified"}}),
                         store_dir=tmp_path)
    assert r2["accepted"] == 1
    assert len(list((tmp_path / "studies").glob("s_*.json"))) == 1
    assert len(list((tmp_path / "_queue").glob("s_*.json"))) == 0


def test_screening_protocol_render_includes_all_fields():
    from living_evidence.tools.find.relevance import ScreeningProtocol
    p = ScreeningProtocol(
        research_question="GLP-1 and cancer?",
        population="cancer-relevant pops", intervention="GLP-1 RA",
        comparator="any", outcome="any outcome in cancer patients",
        study_design="any human design",
        inclusion=["human GLP-1 study", "cancer outcome OR cancer population"],
        exclusion=["preclinical only"],
        scope_string="short summary",
    )
    r = p.render()
    for needle in ("GLP-1 and cancer?", "Population: cancer-relevant pops",
                   "Outcome: any outcome in cancer patients",
                   "1. human GLP-1 study", "Exclusion criteria:",
                   "1. preclinical only", "Scope summary: short summary"):
        assert needle in r, needle
    assert p.label == "short summary"


def test_coerce_protocol_accepts_string_and_none():
    from living_evidence.tools.find.relevance import coerce_protocol, ScreeningProtocol
    assert coerce_protocol(None) is None
    s = coerce_protocol("just a scope")
    assert isinstance(s, ScreeningProtocol) and s.scope_string == "just a scope"
    p = ScreeningProtocol(scope_string="x")
    assert coerce_protocol(p) is p


def test_judge_receives_full_protocol_text(tmp_path):
    # The whole point of (b): the judge must SEE inclusion/exclusion + PICOS,
    # not just the scope summary. Capture what the judge is handed.
    from living_evidence.tools.find.relevance import ScreeningProtocol, RelevanceJudge
    from living_evidence.tools.schema.models import Relevance

    seen = {}

    class CapturingJudge:
        def judge(self, query, scope, title, abstract):
            seen["scope"] = scope
            return Relevance(relevant=True, confidence=1.0, reason="ok",
                             judged_against=scope.label)

    proto = ScreeningProtocol(
        population="cancer patients", outcome="cardiovascular events",
        inclusion=["human GLP-1 study"], exclusion=["preclinical only"],
        scope_string="GLP-1 and cancer",
    )
    rec = [SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                        pmid="40000009", doi="10.1/q", title="Q", year=2024, abstract="a")]
    run_find_digest(rec, [], gate=FakeGate({"pmid:40000009": {"status": "verified",
                    "title": "Q", "year": 2024}}),
                    store_dir=tmp_path, judge=CapturingJudge(), query="q", scope=proto)
    rendered = seen["scope"].render()
    assert "Outcome: cardiovascular events" in rendered
    assert "1. human GLP-1 study" in rendered
    assert "1. preclinical only" in rendered


def test_narrative_review_excluded_before_judge(tmp_path):
    # A narrative review must be rejected up front, deterministically, and the
    # judge must never see it.
    from living_evidence.tools.schema.models import Relevance
    judged = []

    class SpyJudge:
        def judge(self, query, scope, title, abstract):
            judged.append(title)
            return Relevance(relevant=True, confidence=1.0, reason="x", judged_against="s")

    recs = [
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="50000001", doi="10.1/rev", title="GLP-1 and cancer: a review",
                     year=2026, abstract="...", pub_types=["Journal Article", "Review"]),
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="50000002", doi="10.1/coh", title="GLP-1 cohort",
                     year=2026, abstract="...", pub_types=["Journal Article"]),
    ]
    g = FakeGate({"pmid:50000002": {"status": "verified", "title": "GLP-1 cohort", "year": 2026},
                  "doi:10.1/coh": {"status": "verified", "title": "GLP-1 cohort", "year": 2026}})
    r = run_find_digest(recs, [], gate=g, store_dir=tmp_path, judge=SpyJudge(),
                        query="q", scope="s")
    assert "GLP-1 and cancer: a review" not in judged   # judge never saw the review
    assert "GLP-1 cohort" in judged
    assert r["rejected"] == 1 and r["accepted"] == 1
    rej = list((tmp_path / "_rejected").glob("s_*.json"))
    assert len(rej) == 1


def test_excluded_tiers_is_configurable(tmp_path):
    # With an empty excluded set, a narrative review is NOT screened out by design.
    from living_evidence.tools.schema.models import Relevance

    class YesJudge:
        def judge(self, query, scope, title, abstract):
            return Relevance(relevant=True, confidence=1.0, reason="x", judged_against="s")

    recs = [SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                         pmid="50000003", doi="10.1/r2", title="A review",
                         year=2026, abstract="...", pub_types=["Review"])]
    g = FakeGate({"pmid:50000003": {"status": "verified", "title": "A review", "year": 2026},
                  "doi:10.1/r2": {"status": "verified", "title": "A review", "year": 2026}})
    r = run_find_digest(recs, [], gate=g, store_dir=tmp_path, judge=YesJudge(),
                        query="q", scope="s", excluded_tiers=set())
    assert r["accepted"] == 1 and r["rejected"] == 0


def test_review_flags_low_conf_tiebreak_preprint():
    from living_evidence.tools.pipeline.find_digest import _review_flags
    from living_evidence.tools.schema.models import Study, VenueType, Relevance, Verification

    def s(conf=None, reason="", vstatus=None, relevant=True, venue=VenueType.peer_reviewed_journal):
        return Study(study_id="s_x", venue_type=venue,
                     relevance=Relevance(relevant=relevant, confidence=conf, reason=reason,
                                         judged_against="x"),
                     verification=Verification(status=vstatus) if vstatus else None)

    assert _review_flags(s(conf=0.99, reason="A: ok"), 0.90) == []
    assert any("low confidence" in r for r in _review_flags(s(conf=0.7), 0.90))
    assert any("tiebreak" in r for r in _review_flags(s(conf=0.95, reason="TIEBREAK(0.95): ..."), 0.90))
    assert any("unjudged" in r for r in _review_flags(s(relevant=None), 0.90))
    assert any("preprint" in r for r in _review_flags(s(conf=0.99, vstatus="preprint"), 0.90))
    assert any("preprint" in r for r in _review_flags(s(conf=0.99, venue=VenueType.preprint), 0.90))


def test_find_digest_flags_low_confidence_accepted(tmp_path):
    from living_evidence.tools.schema.models import Relevance
    from living_evidence.tools.schema.mdio import read_md

    class LowConfJudge:
        def judge(self, query, scope, title, abstract):
            return Relevance(relevant=True, confidence=0.6, reason="meh", judged_against="s")

    rec = [SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                        pmid="60000001", doi="10.1/a", title="A", year=2024, abstract="x")]
    g = FakeGate({"pmid:60000001": {"status": "verified", "title": "A", "year": 2024},
                  "doi:10.1/a": {"status": "verified", "title": "A", "year": 2024}})
    r = run_find_digest(rec, [], gate=g, store_dir=tmp_path, judge=LowConfJudge(),
                        query="q", scope="s")
    assert r["accepted"] == 1 and r["flagged"] == 1
    s = read_md(list((tmp_path / "studies").glob("s_*.json"))[0])
    assert s.needs_review is True
    assert any("low confidence" in x for x in s.review_reasons)


def test_find_reports_progress_for_each_record_it_screens(tmp_path):
    records = [SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                            pmid=f"4100000{i}", title=f"T{i}", year=2026, abstract="a")
               for i in range(3)]
    gate = FakeGate({f"pmid:4100000{i}": {"status": "verified"} for i in range(3)})
    frames = []
    run_find_digest(records, [], gate=gate, store_dir=tmp_path, judge=FakeJudge({}),
                    on_progress=frames.append)
    screened = [frame for frame in frames if frame.get("i")]
    assert [frame["i"] for frame in screened] == [1, 2, 3]
    assert all(frame["n"] == 3 for frame in screened)
