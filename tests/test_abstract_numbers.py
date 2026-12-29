"""Reading the numeric results a title and abstract print (fidelity/numbers.py)."""
import pytest

from living_evidence.tools.fidelity.numbers import read_numbers, same_number, words_only


def _read(text, title=""):
    return [(n["kind"], n["value"], n["low"], n["high"]) for n in read_numbers(title, text)]


@pytest.mark.parametrize("text, expected", [
    ("The drug lowered the risk (HR, 0.74; 95% CI, 0.63-0.87).", [("ratio", "0.74", "0.63", "0.87")]),
    ("The hazard ratio was 0.74 (95% confidence interval 0.63 to 0.87).", [("ratio", "0.74", "0.63", "0.87")]),
    ("Risk fell (aHR = 0.74 [95% CI = 0.63, 0.87], P < .001).", [("ratio", "0.74", "0.63", "0.87")]),
    ("Risk was lower [HR]: 0·74, 95% CI: 0·63–0·87).", [("ratio", "0.74", "0.63", "0.87")]),
    ("A pooled risk ratio of 0.95 (95% compatibility interval 0.85-1.06) was found.",
     [("ratio", "0.95", "0.85", "1.06")]),
    ("Lower for colon (OR 0.60, 95% CI 0.50-0.72) and liver cancer (0.81, 0.70-0.94).",
     [("ratio", "0.60", "0.50", "0.72"), ("ratio", "0.81", "0.70", "0.94")]),
    ("Not lower [hazard ratio (HR) = 0.87, 95% confidence interval (CI) 0.62-1.21, P = .39).",
     [("ratio", "0.87", "0.62", "1.21")]),
    ("Effects were null (HR 0.18 [95% CI, 0.18, 1.0]).", [("ratio", "0.18", "0.18", "1.0")]),
])
def test_a_ratio_with_its_interval(text, expected):
    assert _read(text) == expected


def test_both_ends_of_a_range_of_ratios_are_results():
    text = ("Estimates ranged across databases (HR range from 0.83 [0.27–2.57] to 0.95 [0.85-1.06] "
            "against one drug, from 0.78 [0.64-0.96] to 0.93 [0.83-1.04] against another).")
    assert [n[1] for n in _read(text)] == ["0.83", "0.95", "0.78", "0.93"]


def test_a_ratio_without_an_interval():
    assert _read("Use was tied to less cancer (HR 0.73, P = .01).") == [("ratio", "0.73", None, None)]
    # A spread of point estimates is no interval: each end is a result of its own.
    assert _read("Hazard ratios were 0.60-0.77 in all groups.") == [
        ("ratio", "0.60", None, None), ("ratio", "0.77", None, None)]
    assert [n[1] for n in _read("HRs were 0.73, 0.81 and 0.92 for three cancers (P = 0.04).")] == [
        "0.73", "0.81", "0.92"]
    assert _read("It fell (HR 0.73; 95% CI 0.60-0.89). Thus the HR of 0.73 is small.") == [
        ("ratio", "0.73", "0.60", "0.89")]


def test_a_difference_between_groups_with_its_interval():
    assert _read("The risk difference was -1.2 (95% CI -2.1 to -0.3) per 1000 person-years.") == [
        ("difference", "-1.2", "-2.1", "-0.3")]
    assert _read("Mean weight change differed by a mean difference of 4.5 kg (95% CI, 3.1 to 5.9).") == [
        ("difference", "4.5", "3.1", "5.9")]


def test_one_groups_own_rate_is_told_apart():
    text = ("Incidence was 7.5 vs 8.1 per 1000 person-years. The incidence rate was 2.31 "
            "(95% CI 2.10-2.55) per 1000 person-years. Prevalence reached 12.3% (95% CI 10.1-14.6).")
    assert {n[0] for n in _read(text)} == {"one_group"}
    assert [n[1] for n in _read(text)] == ["8.1", "2.31", "12.3"]


@pytest.mark.parametrize("text", [
    "Patients were followed for 5.2 (3.1-7.4) years.",                      # a median and its range
    "We included 12,345 patients aged 45 to 64 between 2010 and 2020.",
    "P values below 0.05 were significant at the 95% CI level.",
    "Among 1.1 million adults, GLP-1 or insulin was started.",
    "Heterogeneity was low (I2 = 12.5%).",
])
def test_numbers_that_are_no_result(text):
    assert [n for n in _read(text) if n[0] != "one_group"] == []


def test_each_number_carries_its_sentence_and_place():
    title = "Drug use and cancer: hazard ratio 0.90 (95% CI 0.80-1.01)"
    numbers = read_numbers(title, "It was tested. Risk fell (HR 0.74; 95% CI 0.63-0.87). Fine.")
    assert [(n["where"], n["text"]) for n in numbers] == [
        ("title", title), ("abstract", "Risk fell (HR 0.74; 95% CI 0.63-0.87).")]
    assert [n["n"] for n in numbers] == [1, 2]


def test_a_result_repeated_word_for_word_is_one_number():
    text = "Risk fell (HR 0.74; 95% CI 0.63-0.87). In conclusion, risk fell (HR 0.74; 95% CI 0.63-0.87)."
    assert len(read_numbers("", text)) == 1
    assert read_numbers("", None) == [] and read_numbers(None, "") == []


def test_numbers_are_compared_at_the_decimals_printed():
    assert same_number("0.7", 0.74) and same_number("0.74", 0.74) and same_number("0.70", 0.7)
    assert not same_number("0.74", 0.7) and not same_number("0.74", None)
    assert same_number("-1.2", -1.2) and not same_number("1.2", -1.2)


def test_results_given_only_in_words_are_counted():
    text = ("This study compared two drugs. Use was associated with a lower risk of colon cancer. "
            "The risk of liver cancer was lower (HR 0.81; 95% CI 0.70-0.94). "
            "No increased risk was found for thyroid cancer. Further research is needed.")
    assert words_only(text) == 2


def test_a_percentage_is_marked_and_equals_the_stored_proportion():
    number = read_numbers("", "The risk difference was 0.2% (95% CI 0.1-0.3%) for one cancer.")[0]
    assert number["kind"] == "difference" and number["percent"] is True
    assert same_number(number["value"], 0.002, percent=True) and same_number("0.2", 0.2, percent=True)
    assert not same_number("0.2", 0.002)


@pytest.mark.parametrize("text, measure", [
    ("Risk fell (HR 0.74; 95% CI 0.63-0.87).", "HR"), ("The adjusted odds ratio was 1.2 (95% CI 1.1-1.3).", "OR"),
    ("Relative risk 0.9 (95% CI 0.8-1.1).", "RR"), ("The aHR was 0.74.", "HR"),
    ("An incidence rate ratio of 0.9 (95% CI 0.8-1.1).", "IRR"),
    ("Subdistribution hazard ratio 0.9 (95% CI 0.8-1.1).", "SHR"),
    ("The risk difference was 1.5 (95% CI 1.1-1.9).", "Risk difference"),
    ("Lower for colon (OR 0.60, 95% CI 0.50-0.72) and liver cancer (0.81, 0.70-0.94).", "OR"),
])
def test_the_measure_is_read_from_the_words_before_it(text, measure):
    assert read_numbers("", text)[-1]["measure"] == measure
