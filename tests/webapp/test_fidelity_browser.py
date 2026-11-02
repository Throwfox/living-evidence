import json
from tests.webapp.conftest import seed_store


def test_saved_fidelity_browsing_is_read_only(app_client):
    client,stores,_=app_client;store=stores/'demo';seed_store(store)
    (store/'fidelity').mkdir()
    rows=[{'study_id':f's_{i}','title':'Example <paper>','verdict':'unjudged' if i else 'overclaim','fetched':'abstract','note':'judge unreachable' if i else None,'headline_claims':[] if i else [{'text':'Headline','verdict':'overclaim','rationale':'Too broad','mapped_claim_ids':['c_1']}]} for i in range(23)]
    (store/'fidelity/map.json').write_text(json.dumps({'studies':rows,'counts':{'overclaim':1,'unjudged':22}}))
    before={str(p):p.read_bytes() for p in store.rglob('*') if p.is_file()}
    r=client.get('/store/demo/fidelity')
    assert r.status_code==200,r.text
    assert 'Example &lt;paper&gt;' in r.text and 'Too broad' in r.text
    assert 'Page 1 of 2' in r.text and 'Studies assessed' in r.text
    assert '1 matching studies' in client.get('/store/demo/fidelity?status=flagged').text
    assert '22 matching studies' in client.get('/store/demo/fidelity?status=unjudged').text
    assert 'No study records match' in client.get('/store/demo/fidelity?q=absent&page=bad').text
    assert 'Page 2 of 2' in client.get('/store/demo/fidelity?page=2').text
    assert before=={str(p):p.read_bytes() for p in store.rglob('*') if p.is_file()}


def test_empty_and_missing_fidelity_are_not_success(app_client):
    client,stores,_=app_client;store=stores/'demo';seed_store(store)
    assert 'No saved detailed assessment' in client.get('/store/demo/fidelity').text
    (store/'fidelity').mkdir()
    (store/'fidelity/map.json').write_text(json.dumps({'studies':[],'counts':{}}))
    response=client.get('/store/demo/fidelity')
    assert response.status_code==200,response.text
    assert 'No studies were assessed' in response.text
    assert 'no study records' in response.text


def test_fidelity_run_preserves_synthesis_and_dashboard_is_explicit(app_client):
    from living_evidence.tools.dashboard.build import assemble_payload
    client, stores, _ = app_client
    store = stores/'demo'; seed_store(store)
    (store/'mismatch').mkdir()
    (store/'mismatch/map.json').write_text(json.dumps({'clusters':[], 'pairs':[], 'threshold':0.25}))
    tracked = [*sorted((store/'canonical_question').glob('*.json')),store/'mismatch/map.json',store/'claims/c_1.json']
    before = {str(p):p.read_bytes() for p in tracked}
    (store/'dashboard.html').write_text('previous dashboard snapshot')
    response = client.post('/store/demo/fidelity')
    assert response.status_code == 200,response.text
    assert before == {str(p):p.read_bytes() for p in tracked}
    assert (store/'dashboard.html').read_text() == 'previous dashboard snapshot'
    payload = assemble_payload(store)
    assert len(payload['questions']) == 2
    assert payload['present']['mismatch'] and payload['present']['fidelity']
    assert payload['fidelity']['counts']['unjudged'] == 1
    assert 'Version selection restores the entire project' in response.text
    assert 'Restore project to this checkpoint' in response.text or 'Not active in this snapshot' in response.text
