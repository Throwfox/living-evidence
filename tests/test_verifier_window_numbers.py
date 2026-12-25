"""The verifier is shown where a claim's numbers are printed when the finding's
quote could not be located, or was located at a place that does not print them
(2026-12-19)."""
import hashlib
from types import SimpleNamespace

import pytest

from living_evidence.tools.extract.chunks import claim_evidence_context, printed_estimate_spans

FILLER = "Baseline characteristics were balanced after matching. " * 120      # ~6,700 characters
PDF_TEXT = (
    "## Methods\n\nAdults with MGUS who used GLP- 1 RAs were compared with non-users.\n\n"
    + FILLER
    + "\n\n## Results\n\nThere was a significant\n\nFIGURE 2 Overall survival.\n\n"
    "37% reduced risk for progression to symptomatic disease or death for patients on "
    "GLP- 1 RAs [HR (95% CI): .63 (.58\u2013.68)], compared to those on other drugs.\n\n"
    + FILLER
    + "\n\nTABLE 2 Cardiovascular outcomes\nStroke | Relative risk | (95% CI) | .52 (.46\u2013.60)\n"
    "Heart failure | Risk difference | (95% CI) | \u22126.9% (\u22127.7%, \u22126.1%)\n"
)
SHA = hashlib.sha256(PDF_TEXT.encode("utf-8")).hexdigest()


def span(field, quote, valid=True):
    start = PDF_TEXT.find(quote) if valid else None
    return SimpleNamespace(field=field, quote=quote, valid=valid, document_sha256=SHA,
                           start_char=start, end_char=None if start is None else start + len(quote))


def claim(value, ci, *evidence):
    return SimpleNamespace(finding=SimpleNamespace(value=value, ci=ci), evidence=list(evidence))


POPULATION = span("population", "Adults with MGUS")
BROKEN_QUOTE = span("finding", "There was a significant 37% reduced risk for progression", valid=False)


def test_the_passage_that_prints_the_numbers_is_shown_when_the_finding_quote_was_not_located():
    context, error = claim_evidence_context(claim(0.63, [0.58, 0.68], POPULATION, BROKEN_QUOTE), PDF_TEXT)
    assert error is None
    assert ".63 (.58\u2013.68)" in context and "Adults with MGUS" in context
    assert context.index(".63 (.58") < context.index("Adults with MGUS")        # the result comes first
    # before: only the window around the population quote, which ends before the result
    alone, _ = claim_evidence_context(claim(None, None, POPULATION, BROKEN_QUOTE), PDF_TEXT)
    assert ".63 (.58" not in alone


def test_a_claim_with_no_located_quote_at_all_is_still_checked_when_its_numbers_are_printed():
    context, error = claim_evidence_context(claim(0.52, [0.46, 0.6], BROKEN_QUOTE), PDF_TEXT)
    assert error is None and "Stroke | Relative risk | (95% CI) | .52 (.46\u2013.60)" in context


@pytest.mark.parametrize("value, ci", [(0.531, [0.507, 0.556]), (0.63, [0.58, 0.69]), (0.6, [0.58, 0.68])])
def test_numbers_that_the_paper_does_not_print_add_nothing(value, ci):
    # an invented estimate, a wrong upper bound, a wrong estimate: no passage is found
    assert printed_estimate_spans(SimpleNamespace(value=value, ci=ci), PDF_TEXT) == []
    context, error = claim_evidence_context(claim(value, ci, BROKEN_QUOTE), PDF_TEXT)
    assert context is None and error == "claim has no valid source evidence span"
    context, error = claim_evidence_context(claim(value, ci, POPULATION, BROKEN_QUOTE), PDF_TEXT)
    assert error is None and ".63 (.58" not in context                          # as before


def test_a_located_finding_quote_keeps_the_window_as_it_was():
    located = span("finding", "Stroke | Relative risk | (95% CI) | .52 (.46\u2013.60)")
    context, error = claim_evidence_context(claim(0.52, [0.46, 0.6], located), PDF_TEXT)
    assert error is None and context.count("[source characters") == 1


@pytest.mark.parametrize("text, value, ci", [
    ("the HR was 0.92, 95% CI: 0.84\u2013 1.01, p = 0.071", 0.92, [0.84, 1.01]),
    ("HR 0.90 (95% CI 0.80 to 1.00)", 0.9, [0.8, 1.0]),
    ("Heart failure | \u22126.9% (\u22127.7%, \u22126.1%)", -0.069, [-0.077, -0.061]),
    ("risk difference \u22123.2 (\u22123.7 to \u22122.7)%", -0.032, [-0.037, -0.027]),
    ("aOR | 1.21 | 1.14 | 1.29", 1.21, [1.14, 1.29]),
])
def test_the_ways_a_paper_prints_an_estimate_and_its_interval(text, value, ci):
    spans = printed_estimate_spans(SimpleNamespace(value=value, ci=ci), "x " * 40 + text + " y" * 40)
    assert len(spans) == 1


@pytest.mark.parametrize("text", [
    "HR 0.95 (0.855\u20130.99)",          # 0.85 is not printed, 0.855 is
    "HR 10.9 (10.85\u201310.99)",
    "0.9 was the estimate in an earlier study; much later the interval " + "." * 80 + " 0.85\u20130.99",
])
def test_a_number_inside_a_longer_number_or_far_from_its_interval_does_not_count(text):
    assert printed_estimate_spans(SimpleNamespace(value=0.9, ci=[0.85, 0.99]), text) == []


def test_no_value_or_no_interval_means_no_search():
    assert printed_estimate_spans(SimpleNamespace(value=None, ci=[0.5, 0.7]), PDF_TEXT) == []
    assert printed_estimate_spans(SimpleNamespace(value=0.63, ci=None), PDF_TEXT) == []
    assert printed_estimate_spans(None, PDF_TEXT) == []


def test_a_stretch_of_the_source_is_shown_once_when_the_windows_overlap():
    near = span("outcome", "progression to symptomatic disease or death")          # next to the result
    context, error = claim_evidence_context(claim(0.63, [0.58, 0.68], near, BROKEN_QUOTE), PDF_TEXT)
    assert error is None and context.count(".63 (.58\u2013.68)") == 1 and context.count("[source characters") == 1



CAPTION = span("finding", "FIGURE 2 Overall survival.")        # located, but a caption prints no numbers


def test_the_passage_that_prints_the_numbers_is_shown_when_the_located_quote_does_not_print_them():
    # the quote is the figure caption; the result is a table row about 6,700 characters further on
    context, error = claim_evidence_context(claim(0.52, [0.46, 0.6], POPULATION, CAPTION), PDF_TEXT)
    assert error is None
    assert "Stroke | Relative risk | (95% CI) | .52 (.46\u2013.60)" in context
    assert "FIGURE 2 Overall survival." in context and "Adults with MGUS" in context
    assert context.index(".52 (.46") < context.index("FIGURE 2 Overall survival.")   # the result comes first
    # before: the windows around the caption and the population quote only
    assert context.count("[source characters") == 3


def test_what_is_shown_stays_as_it_was_when_it_already_prints_the_numbers():
    # .63 (.58-.68) is in the window around the caption: nothing is added
    with_numbers, _ = claim_evidence_context(claim(0.63, [0.58, 0.68], POPULATION, CAPTION), PDF_TEXT)
    without_search, _ = claim_evidence_context(claim(None, None, POPULATION, CAPTION), PDF_TEXT)
    assert with_numbers == without_search and ".63 (.58\u2013.68)" in with_numbers


def test_a_located_quote_and_numbers_printed_nowhere_add_nothing():
    invented, _ = claim_evidence_context(claim(0.531, [0.507, 0.556], POPULATION, CAPTION), PDF_TEXT)
    without_search, _ = claim_evidence_context(claim(None, None, POPULATION, CAPTION), PDF_TEXT)
    assert invented == without_search


def test_the_added_passage_is_kept_when_the_other_windows_fill_the_budget():
    context, error = claim_evidence_context(claim(0.52, [0.46, 0.6], POPULATION, CAPTION), PDF_TEXT,
                                            max_chars=4_500)
    assert error is None and ".52 (.46\u2013.60)" in context and len(context) < 4_700


def test_numbers_that_many_rows_share_do_not_move_the_window_off_the_quoted_row():
    # 2026-12-19: "-0.001 (-0.001, -0.001)" is printed in many rows of a table. The claim's quote is a
    # later row; the first three places are other outcomes' rows. The quoted row is already shown, so
    # nothing is added (adding the first three places had pushed the quoted row out of the budget).
    rows = "".join(f"Outcome {i} | GLP-1RA | 239,373 | {300 + i} | -0.001 (-0.001, -0.001) | <0.001\n" + FILLER
                   for i in range(4))
    text = "## Results\n\nTable 4\n" + rows + "Thyroid Cancer | GLP-1RA | 239,373 | 377 | -0.001 (-0.001, -0.001) | <0.001\n"
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    quote = "Thyroid Cancer | GLP-1RA | 239,373 | 377 | -0.001 (-0.001, -0.001) | <0.001"
    start = text.find(quote)
    row = SimpleNamespace(field="finding", quote=quote, valid=True, document_sha256=sha,
                          start_char=start, end_char=start + len(quote))
    context, error = claim_evidence_context(claim(-0.001, [-0.001, -0.001], row), text)
    plain, _ = claim_evidence_context(claim(None, None, row), text)
    assert error is None and context == plain and "Thyroid Cancer | GLP-1RA" in context
