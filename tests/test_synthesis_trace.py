"""Each estimate carries where its number came from: the quote, the section or table, the PMID."""
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import EvidenceSpan
from living_evidence.tools.synthesis.profile import load_profile
from living_evidence.tools.synthesis.synthesize import run_synthesis
from tests.test_synthesis_run import VOCAB, _Store


def _with_evidence(store, claim_id, section, quote):
    from living_evidence.tools.schema.mdio import read_node
    path = store.root / "claims" / f"{claim_id}.json"
    claim = read_node(path)
    claim = claim.model_copy(update={"evidence": [EvidenceSpan(
        field="finding", quote=quote, chunk_id="ch_1", section=section, document_sha256="d")]})
    write_node(claim, path)


def test_an_estimate_carries_its_section_table_and_pmid(tmp_path):
    s = _Store(tmp_path / "store")
    s.study("s_123456")
    s.finding("c_1", "s_123456", value=0.8, ci=(0.6, 0.95), label=None)
    _with_evidence(s, "c_1", "## Table 2. Hazard ratios for incident cancer",
                   "HR 0.80 (0.60-0.95)")
    s.finding("c_2", "s_123456", value=0.7, ci=(0.5, 0.9), label=None, outcome_label="o2")
    _with_evidence(s, "c_2", "## 3.2 Results", "as shown in Table 3, HR 0.70")
    s.finding("c_3", "s_123456", value=0.9, ci=(0.8, 1.0), label=None, outcome_label="o3")
    estimates = run_synthesis(s.root, load_profile(), VOCAB)["estimates"]
    assert estimates["c_1"]["section"] == "Table 2. Hazard ratios for incident cancer"
    assert estimates["c_1"]["table"] == "Table 2" and estimates["c_1"]["pmid"] == "123456"
    assert estimates["c_1"]["source_quote"] == "HR 0.80 (0.60-0.95)"
    assert estimates["c_2"]["section"] == "3.2 Results" and estimates["c_2"]["table"] == "Table 3"
    assert estimates["c_3"]["section"] is None and estimates["c_3"]["table"] is None
