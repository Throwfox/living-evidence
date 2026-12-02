"""The extraction dry run: what would be sent to the models, and what it would cost,
worked out without calling a model, touching the network or writing a file."""
import json

from living_evidence.agent.dual_extractor import DualExtractorReconciler
from living_evidence.tools.cost.prices import price_table
from living_evidence.tools.pipeline.extract_plan import plan_extract, with_estimate
from living_evidence.tools.pipeline.extract_run import run_extract
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Provenance, Study
from living_evidence.tools.state.ledger import SCHEMA_VERSION

MODELS = {
    "extractor_a": "anthropic/claude-haiku-4.5", "extractor_b": "google/gemini-3-flash-preview",
    "judge": "anthropic/claude-sonnet-4.6", "verifier_a": "anthropic/claude-haiku-4.5",
    "verifier_b": "google/gemini-3-flash-preview", "verify_judge": "anthropic/claude-sonnet-4.6",
}
TEXT = "Adults with T2D received GLP-1 RA versus DPP-4i. Thyroid cancer HR 1.20 (0.90-1.60)."


def _forbidden_post(*_args, **_kwargs):
    raise AssertionError("a dry run must not call a model")


def _extractor(post=_forbidden_post):
    return DualExtractorReconciler("k", "anthropic/claude-haiku-4.5",
                                   "google/gemini-3-flash-preview", "anthropic/claude-sonnet-4.6",
                                   post=post, sleep=lambda _s: None)


def _study(store, study_id, *, text=TEXT, **kw):
    write_node(Study(study_id=study_id, venue_type="peer-reviewed-journal",
                     identifiers={"pmid": study_id[2:]}, title=f"Study {study_id}", **kw),
               store / "studies" / f"{study_id}.json")
    if text is not None:
        (store / "fulltext" / f"{study_id}.txt").write_text(text, encoding="utf-8")


def _store(tmp_path):
    store = tmp_path / "store"
    (store / "studies").mkdir(parents=True)
    (store / "fulltext").mkdir()
    # Extracted by a version that recorded no recipe: the imported-store case.
    _study(store, "s_100", claims=["c_old"], extracted_schema_version=SCHEMA_VERSION,
           provenance=Provenance(fetched="full-text"))
    _study(store, "s_200")                 # new, full text on disk
    _study(store, "s_300", text=None)      # new, no full text on disk
    return store


def _snapshot(root):
    return {(str(p.relative_to(root)), p.stat().st_size, p.stat().st_mtime_ns)
            for p in root.rglob("*") if p.is_file()}


def test_plan_lists_only_what_a_run_would_extract(tmp_path):
    plan = plan_extract(_store(tmp_path), _extractor(), scope="GLP-1 RA and cancer")

    assert [(s["study_id"], s["reason"], s["chunks"]) for s in plan["would_extract"]] == [
        ("s_200", "not extracted yet", 1)]
    assert plan["kept_outdated"] == 1
    assert plan["no_local_fulltext"] == 1
    assert plan["up_to_date"] == 0
    assert plan["studies"] == 3


def test_plan_calls_nothing_and_writes_nothing(tmp_path):
    store = _store(tmp_path)
    before = _snapshot(store)

    plan_extract(store, _extractor(), scope="GLP-1 RA and cancer")

    assert _snapshot(store) == before


def test_a_store_from_an_earlier_version_plans_no_extraction_calls(tmp_path):
    store = tmp_path / "store"
    (store / "studies").mkdir(parents=True)
    (store / "fulltext").mkdir()
    for n in range(3):
        _study(store, f"s_10{n}", claims=["c_old"], extracted_schema_version=SCHEMA_VERSION,
               provenance=Provenance(fetched="full-text"))

    report = with_estimate(plan_extract(store, _extractor(), scope="x"), MODELS, price_table({}))

    assert report["would_extract"] == []
    assert sum(report["planned_calls"].values()) == 0
    assert report["estimated_cost_usd"] == {"expected": 0.0, "high": 0.0}
    assert report["summary"].startswith("No extraction calls would be made.")


def test_asking_for_outdated_studies_puts_them_in_the_plan(tmp_path):
    plan = plan_extract(_store(tmp_path), _extractor(), scope="x", reextract_outdated=True)
    assert [s["study_id"] for s in plan["would_extract"]] == ["s_100", "s_200"]
    assert plan["kept_outdated"] == 0


def test_estimate_reports_calls_and_cost_for_the_planned_chunks(tmp_path):
    report = with_estimate(plan_extract(_store(tmp_path), _extractor(), scope="x"),
                           MODELS, price_table({}))

    assert report["planned_calls"]["extractor_a"] == 1
    assert report["planned_calls"]["reconciliation_judge"] == 1
    assert report["estimated_cost_usd"]["expected"] > 0
    assert report["estimated_cost_usd"]["high"] >= report["estimated_cost_usd"]["expected"]
    assert "1 study would be extracted" in report["summary"]
    assert "--reextract-outdated" in report["summary"]


def test_the_run_extracts_exactly_what_the_plan_listed(tmp_path):
    store = _store(tmp_path)
    planned = {s["study_id"] for s in
               plan_extract(store, _extractor(), scope="GLP-1 RA and cancer")["would_extract"]}
    called = []

    def post(_url, _headers, body):
        called.append(json.loads(body)["model"])
        draft = {"population": {"label": "adults"}, "intervention": {"label": "GLP-1 RA"},
                 "outcome": {"label": "thyroid cancer"}}
        return json.dumps({"choices": [{"message": {"content": json.dumps([draft])}}]}).encode()

    result = run_extract(store, _extractor(post), scope="GLP-1 RA and cancer", fetch=None,
                         sleep=lambda _s: None)

    assert planned == {"s_200"}
    assert result["studies_extracted"] == 1 and result["kept_outdated"] == 1
    assert len(called) == 3                # extractor A, extractor B, judge: one chunk


def test_chunks_already_cached_are_not_planned_again(tmp_path):
    def post(_url, _headers, body):
        draft = {"population": {"label": "adults"}, "intervention": {"label": "GLP-1 RA"},
                 "outcome": {"label": "thyroid cancer"}}
        return json.dumps({"choices": [{"message": {"content": json.dumps([draft])}}]}).encode()

    extractor = _extractor(post)
    extractor.set_checkpoint_context(tmp_path / "ckpt", "s_1")
    assert [c["cached"] for c in extractor.chunk_work(TEXT, "x", "T")] == [False]
    extractor.extract(TEXT, "x", "T")
    assert [c["cached"] for c in extractor.chunk_work(TEXT, "x", "T")] == [True]


def test_plan_lists_full_text_acquired_since_the_last_extraction(tmp_path):
    # `acquire-fulltext` marks a study's new full text as waiting for extraction.
    # The run honours that mark, so the plan must too.
    import hashlib
    store = tmp_path / "store"
    (store / "studies").mkdir(parents=True)
    versions = store / "fulltext" / "versions" / "s_100"
    versions.mkdir(parents=True)
    title = "Study s_100 of GLP-1 receptor agonists and thyroid cancer"
    write_node(Study(study_id="s_100", venue_type="peer-reviewed-journal",
                     identifiers={"pmid": "30000100"}, title=title, claims=["c_old"],
                     extracted_schema_version=SCHEMA_VERSION,
                     provenance=Provenance(fetched="full-text")),
               store / "studies" / "s_100.json")
    source = versions / "v1.txt"
    # Acquired full text is checked against the study's identity before use.
    source.write_text(f"{title}\nPMID: 30000100\n\n{TEXT}", encoding="utf-8")
    (store / "fulltext" / "index.json").write_text(json.dumps({"s_100": {
        "active_path": "versions/s_100/v1.txt",
        "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "extraction_pending": True,
    }}), encoding="utf-8")

    plan = plan_extract(store, _extractor(), scope="x")

    assert [(s["study_id"], s["reason"]) for s in plan["would_extract"]] == [
        ("s_100", "full text is new or changed")]


def test_plan_follows_a_protocol_change_into_its_own_cache_namespace(tmp_path):
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.state.ledger import Picos, Protocol, new_state, record_extract, set_protocol
    store = _store(tmp_path)
    state = new_state(str(store), now="2026-01-01")
    set_protocol(state, Protocol(research_question="old", picos=Picos(), scope_string="old"),
                 now="2026-01-01")
    record_extract(state, {}, now="2026-01-01")
    set_protocol(state, Protocol(research_question="new", picos=Picos(), scope_string="new"),
                 now="2026-02-01")
    save_state(state, store)
    seen = {}

    class Spy(DualExtractorReconciler):
        def set_checkpoint_context(self, directory, study_id):
            seen[study_id] = directory
            super().set_checkpoint_context(directory, study_id)

    extractor = Spy("k", "a", "b", "j", post=_forbidden_post, sleep=lambda _s: None)
    plan = plan_extract(store, extractor)

    # The study extracted under the old protocol is forced, in the new namespace.
    assert [s["study_id"] for s in plan["would_extract"]] == ["s_100", "s_200"]
    assert plan["would_extract"][0]["reason"] == "forced"
    assert seen["s_100"].name == "protocol-v2"


def test_estimate_counts_verification_for_cached_chunks_too(tmp_path):
    # After an interrupted run the chunks are cached but their claims still have
    # to be verified, which is paid for. The estimate must include that.
    plan = {"would_extract": [{"study_id": "s_1", "chunks": 2, "chunks_cached": 2}],
            "kept_outdated": 0, "no_local_fulltext": 0, "cannot_chunk": [], "up_to_date": 0,
            "studies": 1, "dry_run": True, "chunk_chars": [], "chunk_chars_all": [10216, 10216]}

    report = with_estimate(plan, MODELS, price_table({}))

    assert report["planned_calls"]["extractor_a"] == 0
    assert report["planned_calls"]["verification_estimated"] > 0
    assert report["estimated_cost_usd"]["expected"] > 0
