from tests.webapp.conftest import seed_store
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import record_checkpoint


def test_checkpoint_summary_uses_recorded_counts_not_live_data(app_client):
    client, stores, _ = app_client
    store=stores/'demo';seed_store(store)
    state=load_state(store)
    record_checkpoint(state,'canonicalize',config={'allow_incomplete':True,'override_reason':'<reason>'},counts={'questions':812,'included_quantitative_claims':0,'excluded_claims':19,'nested':{'long':'x'*500}},now='2026-10-21T06:00:00+00:00',version=1)
    record_checkpoint(state,'extract',config={},counts={},now='2026-10-21T05:00:00+00:00',version=1)
    save_state(state,store)
    before={str(p):p.read_bytes() for p in store.rglob('*') if p.is_file()}
    response=client.get('/store/demo/checkpoints')
    assert response.status_code==200,response.text
    assert '<strong>812</strong> Research questions' in response.text
    assert '<strong>0</strong> Quantitative claims included' in response.text
    assert 'Summary not recorded' in response.text
    assert 'Incomplete normalization / override recorded' in response.text
    assert '&lt;reason&gt;' in response.text
    assert 'x'*500 in response.text
    assert 'Restore canonicalize v1' in response.text
    assert before=={str(p):p.read_bytes() for p in store.rglob('*') if p.is_file()}
