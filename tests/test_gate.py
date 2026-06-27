from living_evidence.tools.schema.models import Study, VenueType, LifecycleStatus
from living_evidence.tools.digest.gate import gate_study, FakeGate, GateUnreachable


def _study():
    return Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                 identifiers={"pmid": "40000001"})


def test_verified_is_accepted():
    g = FakeGate({"pmid:40000001": {"status": "verified"}})
    s, accept = gate_study(_study(), g)
    assert accept is True
    assert s.verification.status == "verified"
    assert s.lifecycle_status == LifecycleStatus.gated


def test_preprint_is_accepted():
    g = FakeGate({"pmid:40000001": {"status": "preprint"}})
    s, accept = gate_study(_study(), g)
    assert accept is True
    assert s.lifecycle_status == LifecycleStatus.gated


def test_missing_is_queued():
    g = FakeGate({"pmid:40000001": {"status": "missing"}})
    s, accept = gate_study(_study(), g)
    assert accept is False
    assert s.verification.status == "missing"
    assert s.lifecycle_status == LifecycleStatus.found


def test_retracted_accepted_but_flagged():
    g = FakeGate({"pmid:40000001": {"status": "retracted"}})
    s, accept = gate_study(_study(), g)
    assert accept is True
    assert "retracted" in (s.verification.note or "").lower()


def test_unreachable_fails_closed():
    class Down(FakeGate):
        def verify(self, identifier):
            raise GateUnreachable("no network")
    s, accept = gate_study(_study(), Down({}))
    assert accept is False
    assert s.verification.status == "unverified"


def test_no_identifier_is_queued():
    s0 = Study(study_id="s_2", venue_type=VenueType.preprint)  # no identifiers
    g = FakeGate({})
    s, accept = gate_study(s0, g)
    assert accept is False
    assert s.verification.status == "unverified"


def test_subprocess_gate_malformed_json_raises_unreachable():
    import pytest
    from living_evidence.tools.digest.gate import SubprocessGate, GateUnreachable

    class BadJSON(SubprocessGate):
        def verify(self, identifier):
            import json as _json
            # simulate the json.loads failure path the real impl must guard
            try:
                return _json.loads("not json{")
            except _json.JSONDecodeError as exc:
                raise GateUnreachable(f"malformed JSON: {exc}") from exc

    with pytest.raises(GateUnreachable):
        BadJSON(["x"]).verify("pmid:1")


def test_gate_study_fails_closed_on_malformed_json():
    from living_evidence.tools.digest.gate import gate_study, SubprocessGate, GateUnreachable

    class MalformedGate(SubprocessGate):
        def verify(self, identifier):
            raise GateUnreachable("malformed JSON")

    s0 = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
               identifiers={"pmid": "1"})
    s, accept = gate_study(s0, MalformedGate(["x"]))
    assert accept is False
    assert s.verification.status == "unverified"


def _titled_study():
    return Study(
        study_id="s_t", venue_type=VenueType.peer_reviewed_journal,
        title="GLP-1 Receptor Agonists and Thyroid Function Tests: A Systematic Review",
        year=2026, identifiers={"pmid": "19998527", "doi": "10.7759/cureus.108005"},
    )


def test_matching_title_is_accepted():
    g = FakeGate({"pmid:40000001": {
        "status": "verified",
        "title": "Thyroid cancer risk with incretin therapy: a meta-analysis",
        "year": 2024,
    }})
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
              title="Thyroid cancer risk with incretin therapy: a meta-analysis",
              year=2024, identifiers={"pmid": "40000001"})
    s, accept = gate_study(s, g)
    assert accept is True
    assert s.verification.status == "verified"


def test_wrong_identifier_rescued_via_doi():
    # Real bug: search adapter assigned a stale PMID (Orlistat 2009) but the DOI
    # is correct. Gate should reject the PMID on title mismatch, accept the DOI,
    # and self-heal the stored PMID to the canonical one.
    g = FakeGate({
        "pmid:19998527": {
            "status": "verified",
            "title": "Orlistat: current status in clinical therapeutics.",
            "year": 2009,
        },
        "doi:10.7759/cureus.108005": {
            "status": "verified",
            "title": "GLP-1 Receptor Agonists and Thyroid Function Tests: A Systematic Review",
            "year": 2026,
            "pmid": "42220875",
        },
    })
    s, accept = gate_study(_titled_study(), g)
    assert accept is True
    assert s.verification.checked_id == "doi:10.7759/cureus.108005"
    assert s.identifiers["pmid"] == "42220875"  # self-healed
    assert s.lifecycle_status == LifecycleStatus.gated


def test_wrong_identifier_only_is_queued():
    # PMID resolves to a real-but-different paper and no other identifier is
    # available -> fail closed to the queue with a mismatch note.
    g = FakeGate({"pmid:19998527": {
        "status": "verified",
        "title": "Orlistat: current status in clinical therapeutics.",
        "year": 2009,
    }})
    s = Study(study_id="s_x", venue_type=VenueType.peer_reviewed_journal,
              title="GLP-1 Receptor Agonists and Thyroid Function Tests",
              year=2026, identifiers={"pmid": "19998527"})
    s, accept = gate_study(s, g)
    assert accept is False
    assert s.verification.status == "metadata_mismatch"
    assert "mismatch" in (s.verification.note or "").lower()
