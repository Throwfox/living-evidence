import json
from tests.webapp.conftest import seed_store


def test_saved_comparison_read_only(app_client):
    client, stores, _ = app_client
    store = stores / 'demo'
    seed_store(store)
    (store / 'mismatch').mkdir(exist_ok=True)
    row = {'claim_id':'c_1','study_id':'s_1','study_title':'Example <study>','question_id':'q_1','effect':'HR','value':0.8,'ci':[0.7,0.9]}
    groups = [{'cluster_id':i,'size':1,'question_ids':['q_1'],'comparison':[row] if i else [row,dict(row,claim_id='c_2')],'agreement':{'verdict':'conflicting' if i==0 else 'concordant','directions':{'increase':int(i==0),'decrease':1,'unknown':0}}} for i in range(23)]
    (store/'mismatch/map.json').write_text(json.dumps({'clusters':groups,'pairs':[{}],'threshold':0.25}))
    before = {str(p):p.read_bytes() for p in store.rglob('*') if p.is_file()}
    r=client.get('/store/demo/mismatch')
    assert r.status_code==200,r.text
    assert 'Page 1 of 2' in r.text
    assert 'Example &lt;study&gt;' in r.text
    assert '1 matching groups' in client.get('/store/demo/mismatch?status=opposing').text
    assert '22 matching groups' in client.get('/store/demo/mismatch?status=single').text
    assert 'No groups match' in client.get('/store/demo/mismatch?q=absent&page=bad').text
    assert 'Page 2 of 2' in client.get('/store/demo/mismatch?page=2').text
    assert before=={str(p):p.read_bytes() for p in store.rglob('*') if p.is_file()}
