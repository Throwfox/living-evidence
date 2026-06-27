from living_evidence.tools.schema.models import Facet


def test_facet_code_list_and_validation():
    f = Facet(label="colorectal cancer",
              code_list=["ICD-10:C18", "ICD-10:C19", "ICD-10:C20"],
              validation="PPV 0.93 vs chart review")
    assert f.code_list == ["ICD-10:C18", "ICD-10:C19", "ICD-10:C20"]
    assert f.validation == "PPV 0.93 vs chart review"


def test_facet_new_fields_default_empty():
    f = Facet(label="x")
    assert f.code_list == []
    assert f.validation is None
