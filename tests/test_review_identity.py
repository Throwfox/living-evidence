from living_evidence.tools.review.identity import (
    norm, study_content_key, claim_content_key,
)
from living_evidence.tools.schema.models import Facet


def test_norm_lowercases_and_collapses():
    assert norm("  Thyroid   Cancer, Incidence!  ") == "thyroid cancer incidence"


def test_study_key_prefers_pmid_then_doi():
    assert study_content_key({"pmid": "42164611", "doi": "10.1/x"}) == "pmid:42164611"
    assert study_content_key({"doi": "10.1/x"}) == "doi:10.1/x"
    assert study_content_key({}) is None


def test_claim_key_stable_under_label_wording_drift():
    o1 = Facet(label="Thyroid cancer incidence")
    o2 = Facet(label="thyroid  cancer, incidence")   # reworded/punctuated
    iv = Facet(label="Tirzepatide")
    cp = Facet(label="Placebo")
    pop = Facet(label="adults")
    k1 = claim_content_key("pmid:1", o1, iv, cp, pop)
    k2 = claim_content_key("pmid:1", o2, iv, cp, pop)
    assert k1 == k2 and k1.startswith("ck_")


def test_claim_key_differs_by_intervention():
    o = Facet(label="Thyroid cancer incidence")
    cp = Facet(label="Placebo")
    pop = Facet(label="adults")
    a = claim_content_key("pmid:1", o, Facet(label="Tirzepatide"), cp, pop)
    b = claim_content_key("pmid:1", o, Facet(label="All incretin"), cp, pop)
    assert a != b


def test_claim_key_differs_by_population():
    o = Facet(label="Thyroid cancer incidence"); iv = Facet(label="Tirzepatide"); cp = Facet(label="Placebo")
    a = claim_content_key("pmid:1", o, iv, cp, Facet(label="adults"))
    b = claim_content_key("pmid:1", o, iv, cp, Facet(label="elderly"))
    assert a != b


def test_claim_key_handles_no_comparator():
    o = Facet(label="MTC diagnosis")
    assert claim_content_key("pmid:1", o, Facet(label="Tirzepatide"), None,
                             Facet(label="adults")).startswith("ck_")
