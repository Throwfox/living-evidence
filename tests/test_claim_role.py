"""Truth table for the read-time claim-role deriver + the --outcomes parser.

Shapes mirror real claims in the glp1-cancer store: the BMI-30-40 subgroup claim
(c_00c946d10c), the primary-outcome breast-cancer claim (c_01ecb491ca), and the
prediabetes main-cohort claim whose subgroup list holds only generic tokens
(c_0267916a72).
"""
import pytest

from living_evidence.tools.claims.role import (
    claim_role, include_claim, parse_roles, ROLES,
)
from living_evidence.tools.schema.models import Claim, Facet, RWEMethods


def _claim(*, is_primary=None, outcome_label="an outcome", population_label="a population",
           subgroup=None, sensitivity=None):
    rwe = None
    if subgroup is not None or sensitivity is not None:
        rwe = RWEMethods(subgroup_analyses=list(subgroup or []),
                         sensitivity_analyses=list(sensitivity or []))
    return Claim(
        claim_id="c_x", study_id="s_x", frame="PICO",
        intervention=Facet(label="GLP-1 RA"),
        outcome=Facet(label=outcome_label, is_primary=is_primary),
        population=Facet(label=population_label),
        rwe=rwe)


def test_primary_from_is_primary():
    assert claim_role(_claim(is_primary=True, outcome_label="locoregional recurrence")) == "primary"


def test_subgroup_when_outcome_names_a_declared_stratum():
    c = _claim(is_primary=False,
               outcome_label="Obesity-associated cancer incidence in BMI 30-40 kg/m² group",
               population_label="Obese nondiabetic adults with BMI 30-40 kg/m²",
               subgroup=["BMI 30-40 kg/m²"])
    assert claim_role(c) == "subgroup"


def test_secondary_when_subgroup_list_is_only_generic_tokens():
    # prediabetes mortality claim: subgroup dimensions are generic; none appear in
    # the main-cohort claim's text -> not a subgroup.
    c = _claim(is_primary=False, outcome_label="All-cause mortality",
               population_label="Adults with prediabetes",
               subgroup=["sex", "age (<60 or ≥60 years)", "hypertension status"])
    assert claim_role(c) == "secondary"


def test_specificity_guard_rejects_bare_generic_token():
    # 'sex' appears in the outcome text, but a bare one-word generic descriptor
    # must not trigger a subgroup match.
    c = _claim(is_primary=False, outcome_label="sex-stratified mortality",
               subgroup=["sex"])
    assert claim_role(c) == "secondary"


def test_sensitivity_when_text_names_a_sensitivity_analysis():
    c = _claim(is_primary=False,
               outcome_label="all-cause mortality (per-protocol 90 day)",
               sensitivity=["per-protocol 90 day"])
    assert claim_role(c) == "sensitivity"


def test_subgroup_takes_precedence_over_sensitivity():
    c = _claim(is_primary=False, outcome_label="cancer incidence in BMI 30-40 kg/m²",
               subgroup=["BMI 30-40 kg/m²"], sensitivity=["BMI 30-40 kg/m²"])
    assert claim_role(c) == "subgroup"


def test_sensitivity_self_declared_label_survives_paraphrased_list_entry():
    # Real glp1-cancer case (c_1ecc618126): the label announces itself as a
    # sensitivity analysis, but rwe.sensitivity_analyses paraphrases the
    # exclusion in different words, so the stratum-text substring match misses.
    c = _claim(is_primary=False,
               outcome_label="Incident pancreatic cancer (sensitivity analysis: "
                              "excluding follow-up <6 months)",
               sensitivity=["Excluding patients with follow-up duration less than 6 months"])
    assert claim_role(c) == "sensitivity"


def test_subgroup_self_declared_label_survives_paraphrased_list_entry():
    c = _claim(is_primary=False,
               outcome_label="Cancer incidence (subgroup analysis: statin users)",
               subgroup=["Patients concurrently prescribed a statin"])
    assert claim_role(c) == "subgroup"


def test_self_declared_fallback_requires_nonempty_backing_list():
    # A label that merely mentions "sensitivity analysis" with no backing
    # rwe.sensitivity_analyses entry must not trigger the fallback.
    c = _claim(is_primary=False,
               outcome_label="All-cause mortality (no sensitivity analysis performed)")
    assert claim_role(c) == "secondary"


def test_self_declared_fallback_does_not_match_bare_sensitivity_mention():
    # "insulin sensitivity" is a clinical term, not a sensitivity-analysis
    # self-declaration; the fallback requires the literal phrase
    # "sensitivity analysis", not just the word "sensitivity".
    c = _claim(is_primary=False, outcome_label="Change in insulin sensitivity",
               sensitivity=["some unrelated stratum"])
    assert claim_role(c) == "secondary"


def test_unknown_primary_no_rwe_is_secondary():
    assert claim_role(_claim(is_primary=None)) == "secondary"


def test_is_primary_false_no_rwe_is_secondary():
    assert claim_role(_claim(is_primary=False)) == "secondary"


@pytest.mark.parametrize("spec", [None, "", "   ", "all", "ALL"])
def test_parse_roles_keep_all(spec):
    assert parse_roles(spec) is None


def test_parse_roles_main_expands():
    assert parse_roles("main") == {"primary", "secondary"}


def test_parse_roles_explicit_list_case_and_space_insensitive():
    assert parse_roles(" Primary , Secondary ") == {"primary", "secondary"}


def test_parse_roles_main_and_extra():
    assert parse_roles("main,subgroup") == {"primary", "secondary", "subgroup"}


def test_parse_roles_unknown_raises():
    with pytest.raises(ValueError):
        parse_roles("bogus")


def test_parse_roles_all_tokens_valid():
    assert parse_roles(",".join(ROLES)) == set(ROLES)


def test_include_claim_none_keeps_all():
    sub = _claim(is_primary=False, outcome_label="cancer in BMI 30-40 kg/m²",
                 subgroup=["BMI 30-40 kg/m²"])
    assert include_claim(sub, None) is True


def test_include_claim_drops_out_of_scope_role():
    sub = _claim(is_primary=False, outcome_label="cancer in BMI 30-40 kg/m²",
                 subgroup=["BMI 30-40 kg/m²"])
    prim = _claim(is_primary=True)
    roles = parse_roles("main")
    assert include_claim(prim, roles) is True
    assert include_claim(sub, roles) is False
