import json
from pathlib import Path
from tests.webapp.conftest import seed_store
from living_evidence.tools.canonical.presentation import input_fingerprint


def seed_questions(stores):
    store=stores/'demo';seed_store(store)
    # Replace the two fixture groups with a paginated saved result.
    for p in (store/'canonical_question').glob('q_*.json'):p.unlink()
    for n in range(25):
        q={'question_id':f'q_{n:03}', 'key':{'population':'t2d','intervention':'glp1-ra',
            'comparator':'non-user','outcome':f'outcome-{n:03}','study_system':'human'},
            'status':'provisional' if n%2 else 'validated','answered_by':['c_1'],
            'narrative_answered_by':[]}
        (store/'canonical_question'/f"{q['question_id']}.json").write_text(json.dumps(q))
    (store/'formal-synthesis-status.json').write_text(json.dumps({'incomplete':True,
        'override':{'reason':'test exploration','reasons_overridden':['semantic tasks remain']},
        'watermark':'INCOMPLETE NORMALIZATION — EXCLUSIONS APPLY',
        'excluded_claims':3,'exclusion_counts':{'relevance:out_of_scope':3}}))
    return store


def test_saved_question_browser_filters_pages_and_preserves_legacy_boundary(app_client):
    client,stores,_=app_client;store=seed_questions(stores)
    before={str(p):p.read_bytes() for p in store.rglob('*') if p.is_file()}
    response=client.get('/store/demo/canonicalize')
    assert response.status_code==200,response.text
    assert 'Exploratory results' in response.text and 'test exploration' in response.text
    assert '25 matching questions' in response.text and 'Page 1 of 2' in response.text
    assert 'q_019' in response.text and 'q_020' not in response.text
    assert 'Not recorded in this earlier run' in response.text
    response=client.get('/store/demo/canonicalize?page=2')
    assert 'q_024' in response.text and 'q_000' not in response.text
    response=client.get('/store/demo/canonicalize?q=outcome-024')
    assert '1 matching questions' in response.text
    response=client.get('/store/demo/canonicalize?status=validated')
    assert '13 matching questions' in response.text
    response=client.get('/store/demo/canonicalize?question=q_024')
    assert 'Question details' in response.text and 'Associated evidence' in response.text
    assert 'c_1' in response.text
    response=client.get('/store/demo/canonicalize?q=%3Cscript%3E&page=bad')
    assert 'No questions match' in response.text and '<script>' not in response.text
    assert before=={str(p):p.read_bytes() for p in store.rglob('*') if p.is_file()}


def test_exact_exclusions_and_stale_input_warning(app_client):
    client,stores,_=app_client;store=seed_questions(stores)
    report={'created_at':'2026-10-21T00:00:00+00:00','input_fingerprint':input_fingerprint(store),
        'result':{'excluded_claims':1,'exclusion_counts':{'relevance:out_of_scope':1}},
        'excluded':[{'claim_id':'c_excluded','study_id':'s_1','reason':'relevance:out_of_scope'}]}
    (store/'canonicalization-report.json').write_text(json.dumps(report))
    response=client.get('/store/demo/canonicalize?reason=relevance%3Aout_of_scope')
    assert response.status_code==200,response.text
    assert 'c_excluded' in response.text
    assert 'earlier input state' not in response.text
    path=store/'claims/c_1.json';data=json.loads(path.read_text());data['review_reasons'].append('new issue');path.write_text(json.dumps(data))
    assert 'earlier input state' in client.get('/store/demo/canonicalize').text


def test_new_run_records_exact_exclusion_ids(tmp_path):
    from tests.test_canonical_rollup import _setup,_coded_claim
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import ClaimRelevance
    from living_evidence.tools.canonical.rollup import build_canonical_questions
    store,vroot=_setup(tmp_path)
    write_node(_coded_claim('c_good','MACE'),store/'claims/c_good.json')
    bad=_coded_claim('c_bad','MACE').model_copy(update={'relevance':ClaimRelevance(disposition='out_of_scope',reason='outside scope')})
    write_node(bad,store/'claims/c_bad.json')
    result=build_canonical_questions(store,vocab_root=vroot,allow_incomplete=True,override_reason='test')
    report=json.loads((store/'canonicalization-report.json').read_text())
    assert result['excluded_claims']==1
    assert report['excluded']==[{'claim_id':'c_bad','study_id':'s_1','reason':'relevance:out_of_scope'}]
    assert report['input_fingerprint']==input_fingerprint(store)
    assert len(report['question_ids'])==1
