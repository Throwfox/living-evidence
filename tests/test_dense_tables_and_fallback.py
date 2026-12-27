"""Dense tables are cut by their number of estimates, and a chunk survives one
extractor failing (both found in the five-paper pilot of 17 December 2026)."""
import json

import pytest

from living_evidence.agent.dual_extractor import DualExtractorReconciler
from living_evidence.tools.extract.chunks import (
    DEFAULT_MAX_TABLE_ESTIMATES, interval_count, plan_chunks, table_header_for_chunk,
)
from living_evidence.tools.extract.extractor import ExtractorUnreachable


def _table(rows: int, per_row: int = 2, label: str = "Table 3") -> str:
    lines = [label, "Hazard ratios by cancer site", "Site | All HR | (95% CI) | Women HR | (95% CI)"]
    for i in range(rows):
        cells = " | ".join(f"0.{50 + i % 40} | (0.{30 + i % 20:02d}{i % 10}, 0.{70 + i % 20}{i % 10})"
                           for _ in range(per_row))
        lines.append(f"Site {i} | {cells}")
    return "\n".join(lines)


def test_intervals_are_counted_and_counts_or_ranges_of_whole_numbers_are_not():
    assert interval_count("Melanoma | 0.64 | (0.477, 0.858) | 0.49 | (0.321, 0.756)") == 2
    assert interval_count("HR 0.72 (0.60–0.87); RD −0.31 (−0.59, 0.06)") == 2
    assert interval_count("Male | 76,422 (36.9) | 358,309 (39.3) | <0.001 | aged 18-75") == 0


def test_a_dense_table_is_cut_at_row_ends_by_its_number_of_estimates():
    text = "## Results\n\nSome prose.\n\n" + _table(65) + "\n\n## Discussion\n\nEnd."
    plan = plan_chunks(text)
    assert plan.coverage_complete
    pieces = [c for c in plan.chunks if "Site " in c.text]
    assert len(pieces) == 4                                     # 130 estimates, 40 a piece
    assert all(interval_count(c.text) <= DEFAULT_MAX_TABLE_ESTIMATES for c in pieces)
    assert all(c.text.rstrip().split("\n")[-1].startswith("Site ") for c in pieces[:-1])
    # no row is sent twice, and every piece after the first gets the table's heading
    rows = [line for c in pieces for line in c.text.split("\n") if line.startswith("Site ") and "| 0." in line]
    assert len(rows) == len(set(rows)) == 65
    for later in pieces[1:]:
        assert later.text.startswith("Site ")
        assert table_header_for_chunk(text, later).startswith("Table 3\nHazard ratios by cancer site")
    assert table_header_for_chunk(text, pieces[0]) is None


def test_a_table_without_intervals_is_not_cut_and_the_rule_can_be_switched_off():
    baseline = "\n".join(["Table 1", "Baseline characteristics", "Characteristic | Users | Non-users | SMD"]
                         + [f"Row {i} | 76,422 (36.9) | 358,309 (39.3) | 0.0{i % 10}" for i in range(80)])
    text = "## Methods\n\nText.\n\n" + baseline
    assert len(plan_chunks(text).chunks) == 1
    dense = "## Results\n\nText.\n\n" + _table(65)
    assert len(plan_chunks(dense, max_table_estimates=None).chunks) == 1


def test_small_tables_are_grouped_only_up_to_the_limit():
    text = "## Results\n\nText.\n\n" + "\n\n".join(_table(8, label=f"Table {n}") for n in range(1, 6))
    plan = plan_chunks(text)                                    # 5 tables x 16 estimates
    assert [interval_count(c.text) for c in plan.chunks] == [32, 32, 16]
    assert plan.chunks[1].text.lstrip().startswith("Table 3")   # no table repeated as overlap


def test_prose_after_a_table_does_not_repeat_its_rows():
    text = ("## Results\n\n" + "A sentence of prose. " * 400 + "\n\n" + _table(10) + "\n\n## Discussion\n\n"
            + "More prose here. " * 800)
    plan = plan_chunks(text)
    after = [c for c in plan.chunks if c.core_start_char >= text.index("## Discussion")]
    assert after and all("Site 0 |" not in c.text for c in after)


# --- one extractor failing -------------------------------------------------------

DRAFT = {
    "frame": "PICO", "claim_relevance": {"disposition": "protocol_specific", "reason": "in scope"},
    "population": {"label": "Adults with obesity", "quote": "adults with obesity", "confidence": 0.9},
    "intervention": {"label": "Semaglutide", "quote": "semaglutide", "confidence": 0.9},
    "comparator": {"label": "No GLP-1 RA use", "quote": "non-users", "confidence": 0.9},
    "outcome": {"label": "Thyroid cancer", "quote": "thyroid cancer", "confidence": 0.9},
    "finding": {"effect": "HR", "value": 1.2, "ci": [0.9, 1.6], "direction": "null",
                "quote": "the HR for thyroid cancer was 1.20 (95% CI 0.90-1.60)"},
}
PAPER = ("## Results\n\nIn adults with obesity, semaglutide users were compared with non-users; "
         "the HR for thyroid cancer was 1.20 (95% CI 0.90-1.60).")


def _reply(content) -> bytes:
    text = content if isinstance(content, str) else json.dumps(content)
    return json.dumps({"choices": [{"message": {"content": text}}],
                       "usage": {"prompt_tokens": 10, "completion_tokens": 5}}).encode()


def _extractor(broken: set[str], tmp_path):
    asked = []

    def post(_url, _headers, body):
        model = json.loads(body)["model"]
        asked.append(model)
        if model in broken:
            return _reply('[{"frame": "PICO", "finding": {"quote": "cut off in the mid')
        return _reply([DRAFT])

    extractor = DualExtractorReconciler("k", "a", "b", "judge", post=post, sleep=lambda _s: None,
                                        study_context=False)
    extractor.set_checkpoint_context(tmp_path / "chunks", "s_1")
    return extractor, asked


@pytest.mark.parametrize("broken, kept", [({"a"}, "extractor_b"), ({"b"}, "extractor_a")])
def test_one_extractor_failing_keeps_the_others_drafts_flagged(tmp_path, broken, kept):
    extractor, asked = _extractor(broken, tmp_path)
    drafts = extractor.extract(PAPER, "scope", "Title")
    assert len(drafts) == 1 and drafts[0]["finding"]["value"] == 1.2
    assert {"finding", "comparator", "outcome"} <= set(drafts[0]["_review"])   # a person must look
    assert "judge" not in asked                                 # nothing to compare
    assert extractor.last_chunk_completion["coverage_status"] == "complete"
    note = next(t for t in extractor.last_trace if t["role"] == "single_extractor")
    assert note["kept"] == kept and "unparseable" in note["failure"]
    saved = json.loads(next((tmp_path / "chunks").glob("ch_*.json")).read_text())
    assert saved["status"] == "success"
    assert [t["role"] for t in saved["call_trace"]] == ["extractor_a", "extractor_b", "single_extractor"]


def test_both_extractors_failing_still_fails_the_chunk(tmp_path):
    extractor, asked = _extractor({"a", "b"}, tmp_path)
    with pytest.raises(ExtractorUnreachable):
        extractor.extract(PAPER, "scope", "Title")
    assert "b" in asked and "judge" not in asked
    saved = json.loads(next((tmp_path / "chunks").glob("ch_*.json")).read_text())
    assert saved["status"] == "failure" and "extractor_a" in saved["error"] and "extractor_b" in saved["error"]
