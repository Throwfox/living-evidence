from living_evidence.tools.state.ledger import (
    SCHEMA_VERSION, new_state, record_watermark)
from living_evidence.tools.state.io import save_state, load_state
from living_evidence.tools.schema.models import Study, VenueType


def test_schema_version_is_int():
    assert isinstance(SCHEMA_VERSION, int) and SCHEMA_VERSION >= 2


def test_record_watermark_roundtrips(tmp_path):
    st = new_state(str(tmp_path), now="2026-06-19T00:00:00Z")
    assert st.watermarks == {}
    record_watermark(st, "pubmed", "2026-06-19", now="2026-06-19T01:00:00Z")
    assert st.watermarks["pubmed"] == "2026-06-19"
    assert st.updated == "2026-06-19T01:00:00Z"
    save_state(st, str(tmp_path))
    assert load_state(str(tmp_path)).watermarks["pubmed"] == "2026-06-19"


def test_study_extracted_schema_version_backcompat():
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal)
    assert s.extracted_schema_version is None
    raw = s.model_dump(mode="json"); raw.pop("extracted_schema_version", None)
    assert Study.model_validate(raw).extracted_schema_version is None
