import json
from tests.webapp.conftest import seed_store
from living_evidence.tools.review import terminology as service


def setup_project(stores):
    store=stores/'demo';seed_store(store)
    p=store/'claims/c_1.json';c=json.loads(p.read_text())
    c['content_key']='ck_one';c['outcome']['code']='old';p.write_text(json.dumps(c))
    service.atomic(store/'_audit/terminology.json',{'entries':{
        'outcomes:old':{'code':'old','label':'Old name','definition':'All deaths','dimension':'outcomes','status':'provisional'},
        'outcomes:new':{'code':'new','label':'All-cause death','definition':'All deaths','dimension':'outcomes','status':'validated'}
    },'history':[],'decisions':{}})
    return store


def test_merge_audit_conflicts_and_exports(app_client):
    client,stores,_=app_client;store=setup_project(stores)
    before=(store/'claims/c_1.json').read_bytes();d=service.catalog(store)
    payload={'revision':d['revision'],'action':'merge','key':'outcomes:old','target':'outcomes:new','reason':'Equivalent'}
    assert client.post('/store/demo/terminology/save',json={**payload,'revision':'stale'}).status_code==409
    assert client.post('/store/demo/terminology/save',json=payload,headers={'Origin':'https://other.example'}).status_code==403
    assert (store/'claims/c_1.json').read_bytes()==before
    response=client.post('/store/demo/terminology/save',json=payload)
    assert response.status_code==200,response.text
    assert json.loads((store/'claims/c_1.json').read_text())['outcome']['code']=='new'
    assert client.post('/store/demo/terminology/save',json=payload).status_code==409
    full=client.get('/store/demo/terminology/export/complete').json()
    assert full['entries']['outcomes:old']['merged_into']=='new'
    assert any(u['key']=='outcomes:new' for u in full['mappings'])
    history=client.get('/store/demo/terminology/export/history').json()['history']
    assert history[-1]['before']['outcomes:old']['label']=='Old name'
    assert history[-1]['affected_uses'][0]['claim_id']=='c_1'
    root=service.effective_vocab_root(store);rows=json.loads((root/'outcomes.json').read_text())
    assert not any(e['code']=='old' for e in rows)
    assert 'Old name' in next(e for e in rows if e['code']=='new')['synonyms']


def test_mapping_does_not_validate_shared_entry(app_client):
    client,stores,_=app_client;store=setup_project(stores)
    response=client.post('/store/demo/terminology/save',json={'revision':service.revision(store),'action':'mapping','claim_id':'c_1','field':'outcome','status':'confirmed','note':'Checked'})
    assert response.status_code==200,response.text
    saved=service.catalog(store)
    assert saved['decisions']['c_1:outcome']['status']=='confirmed'
    assert saved['entries']['outcomes:old']['status']=='provisional'


def test_direct_reviews_reload(app_client):
    client,stores,_=app_client;store=setup_project(stores)
    response=client.post('/store/demo/review/save',json={'revision':service.revision(store),'reviews':{'studies':{},'claims':{'ck_one':{'verdict':'approve','note':'Checked'}}}})
    assert response.status_code==200,response.text
    assert json.loads((store/'reviews/demo.json').read_text())['claims']['ck_one']['verdict']=='approve'
    from living_evidence.tools.review.generate import generate_review_html
    html=generate_review_html(store,'demo').read_text()
    assert '"saved_reviews"' in html and '"verdict": "approve"' in html
    assert list((store/'_checkpoints/reviews-import').glob('v*/state.json'))


def test_secondary_code_merge_preserves_original_expression(app_client):
    client,stores,_=app_client;store=setup_project(stores)
    path=store/'claims/c_1.json';claim=json.loads(path.read_text())
    claim['codes']={'rwe.data_source_name':'ehr-one'}
    claim['rwe']={'data_source_name':'Original EHR wording'}
    path.write_text(json.dumps(claim))
    saved=service.read(store/'_audit/terminology.json')
    for code in ['ehr-one','ehr-two']:
        saved['entries']['data_sources:'+code]={'code':code,'label':code,'dimension':'data_sources','status':'provisional'}
    service.atomic(store/'_audit/terminology.json',saved)
    before=path.read_bytes();revision=service.revision(store)
    invalid={'revision':revision,'action':'merge','key':'data_sources:ehr-one','target':'outcomes:new','reason':'test'}
    assert client.post('/store/demo/terminology/save',json=invalid).status_code==409
    assert path.read_bytes()==before
    response=client.post('/store/demo/terminology/save',json={**invalid,'target':'data_sources:ehr-two'})
    assert response.status_code==200,response.text
    changed=json.loads(path.read_text())
    assert changed['codes']['rwe.data_source_name']=='ehr-two'
    assert changed['rwe']['data_source_name']=='Original EHR wording'
