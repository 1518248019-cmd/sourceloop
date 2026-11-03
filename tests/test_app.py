import asyncio
import json
import httpx
import pytest
from fastapi.testclient import TestClient
import app as sl

TEXT='A fictional study proves coffee prevents heart disease for everyone. https://example.org/study'
QUOTE='The fictional observational study cannot establish causation.'
def run(c): return asyncio.run(c)
def claim(): return {'id':'C1','text':'Coffee prevents heart disease for everyone.','original_quote':TEXT.split(' https:')[0],'source_ids':['S1']}
def source(status='retrieved'): return {'id':'S1','url':'https://example.org/study','title':'Fixture','status':status,'text':QUOTE if status=='retrieved' else '', 'truncated':False,'error':''}
def assessment(verdict='supported',quote=QUOTE): return {'claim_id':'C1','verdict':verdict,'reason':'Evidence-based fixture review.','evidence':[{'source_id':'S1','quote':quote}],'evidence_chain':['The source quote is relevant to the claim.'],'limitations':[],'needs_review':False}
@pytest.fixture
def configured(monkeypatch,tmp_path):
    monkeypatch.setenv('API_KEY','test-not-real')
    monkeypatch.setenv('API_BASE_URL','https://api.example.com/v1')
    monkeypatch.setenv('SAVE_RUNS','false')
    monkeypatch.setattr(sl,'ROOT',tmp_path)
    for r in 'ABC':
        monkeypatch.setenv(r+'_MODEL','fixture-'+r)
        monkeypatch.delenv(r+'_API_KEY',raising=False)
        monkeypatch.delenv(r+'_API_BASE_URL',raising=False)
def pipeline(monkeypatch,disputed,tie=False):
    calls=[]
    async def model(role,task,data,schema,usage):
        calls.append(role)
        usage.append({'role':role,'usage':{'total_tokens':10}})
        if schema is sl.Extraction: return sl.Extraction(claims=[claim()])
        if schema is sl.Scorecard:
            scores=[]
            for candidate_id,review in data['candidates'].items():
                candidate=review['assessments'][0]['reason']
                parts=(3,3,3,3) if tie else ((4,4,3,3) if 'Model B' in candidate else (3,2,2,2))
                scores.append({'claim_id':'C1','candidate_id':candidate_id,'relevance':parts[0],
                               'inference':parts[1],'scope':parts[2],'counterevidence':parts[3],
                               'reason':'Fixture peer score.'})
            return sl.Scorecard(scores=scores)
        verdict='partially_supported' if disputed and role=='A' else 'insufficient_evidence'
        a=assessment(verdict)
        a['reason']=f'Model {role} fixture review.'
        return sl.Review(assessments=[a])
    async def fetch(*a): return source()
    monkeypatch.setattr(sl,'call_model',model)
    monkeypatch.setattr(sl,'fetch_source',fetch)
    return calls
@pytest.mark.parametrize('disputed,count',[(True,10),(False,7)])
def test_full_pipeline(monkeypatch,configured,disputed,count):
    calls=pipeline(monkeypatch,disputed)
    events=[]
    async def emit(*e): events.append(e)
    result=run(sl.run_check(TEXT,emit))
    assert len(calls)==count
    assert bool(result['revisions'])==disputed
    assert bool(result['disputed_claim_ids'])==disputed
    assert result['final']['assessments'][0]['evidence'][0]['quote_verified']
    assert result['final']['assessments'][0]['selected_role']=='B'
    assert len(result['peer_scores'])==6
    assert {r['reviewer'] for r in result['peer_scores']}==set('ABC')
    assert all(r['reviewer']!=r['candidate'] for r in result['peer_scores'])
    assert events[-1][0]=='score'
def test_tied_peer_scores_remain_unresolved(monkeypatch,configured):
    pipeline(monkeypatch,True,tie=True)
    async def emit(*e): pass
    result=run(sl.run_check(TEXT,emit))
    assert result['final']['assessments'][0]['verdict']=='unresolved'
    assert result['standings'][0]['winner'] is None
def test_unanimous_verdict_without_chain_winner(monkeypatch,configured):
    pipeline(monkeypatch,False,tie=True)
    async def emit(*e): pass
    result=run(sl.run_check(TEXT,emit))
    assert result['final']['assessments'][0]['verdict']=='insufficient_evidence'
    assert result['final']['assessments'][0]['selected_role'] is None
    assert result['standings'][0]['status']=='consensus_without_winner'
def test_incomplete_scorecard_rejected():
    card=sl.Scorecard(scores=[{'claim_id':'C1','candidate_id':'P1','relevance':3,'inference':3,
                               'scope':3,'counterevidence':3,'reason':'Test.'}]*2)
    with pytest.raises(sl.ModelFailure): sl.validate_scorecard(card,[claim()],('B','C'),'A')
def test_fabricated_quote_downgraded():
    a=sl.check_review(sl.Review(assessments=[assessment(quote='Invented')]),[claim()],[source()])['assessments'][0]
    assert a['verdict']=='insufficient_evidence' and a['model_verdict']=='supported'
    assert not a['evidence'] and a['needs_review']
def test_unassociated_source_rejected():
    c={**claim(),'source_ids':[]}
    a=sl.check_review(sl.Review(assessments=[assessment()]),[c],[source()])['assessments'][0]
    assert not a['evidence']
def test_unavailable_source_rejected():
    a=sl.check_review(sl.Review(assessments=[assessment()]),[claim()],[source('unavailable')])['assessments'][0]
    assert a['verdict']=='insufficient_evidence'
def test_duplicate_claim_rejected():
    with pytest.raises(sl.ModelFailure): sl.check_review(sl.Review(assessments=[assessment(),assessment()]),[claim()],[source()])
def test_extraction_grounding():
    c={**claim(),'original_quote':'Invented sentence'}
    with pytest.raises(sl.ModelFailure): sl.validate_extraction(sl.Extraction(claims=[c]),TEXT,{'S1'})
@pytest.mark.parametrize('ids,known,kept',[(['S999'],{'S1'},[]),(['S1','S2','S1'],{'S1'},['S1']),(['S1'],set(),[])])
def test_unknown_source_ids_dropped(ids,known,kept):
    warnings=[]
    claims=sl.validate_extraction(sl.Extraction(claims=[{**claim(),'source_ids':ids}]),TEXT,known,warnings)
    assert claims[0]['source_ids']==kept and len(warnings)==1 and 'C1' in warnings[0]
def test_known_sources_add_no_warning():
    warnings=[]
    sl.validate_extraction(sl.Extraction(claims=[claim()]),TEXT,{'S1'},warnings)
    assert warnings==[]
@pytest.mark.parametrize('url',['http://127.0.0.1','http://169.254.169.254/latest/meta-data','http://[::1]/','file:///etc/passwd','https://example.org:8000','http://user:secret@example.org'])
def test_private_and_invalid_urls_blocked(url):
    with pytest.raises(ValueError): run(sl.validate_public_url(url))
def test_url_parsing():
    assert sl.extract_urls('[link](https://example.org/a). https://example.org/a')==['https://example.org/a']

def test_search_sources_join_claim_before_review(monkeypatch,configured):
    pipeline(monkeypatch,False)
    async def search(claims,existing,warnings):
        assert not existing and claims[0]['source_ids']==[]
        claims[0]['source_ids']=['S1']
        return [source() | {'via':'search'}]
    monkeypatch.setattr(sl,'search_claim_sources',search)
    async def emit(*args): pass
    result=run(sl.run_check(TEXT.split(' https:')[0],emit,search_enabled=True))
    assert result['search_enabled'] and result['claims'][0]['source_ids']==['S1']
    assert result['sources'][0]['via']=='search'
    assert result['final']['assessments'][0]['evidence'][0]['quote_verified']

def test_history_list_read_clear(monkeypatch,tmp_path):
    monkeypatch.setattr(sl,'ROOT',tmp_path)
    run_id='a'*32
    directory=tmp_path/'runs'; directory.mkdir()
    (directory/(run_id+'.json')).write_text(json.dumps({'run_id':run_id,'created_at':'2026-11-02T00:00:00Z',
        'input':'A saved claim','claims':[{'id':'C1','text':'A saved claim'}], 'search_enabled':True,
        'final':{'assessments':[{'claim_id':'C1','verdict':'supported','reason':'Supported by source.'}]}}),encoding='utf-8')
    with TestClient(sl.app) as client:
        item=client.get('/api/history').json()['items'][0]
        assert item['search_enabled'] is True
        assert item['input']=='A saved claim' and item['outcomes'][0]['verdict']=='supported'
        assert client.get('/api/history/'+run_id).json()['input']=='A saved claim'
        assert 'A saved claim' in client.get('/api/history/'+run_id+'/export/md').text
        assert client.get('/api/history/'+run_id+'/export/pdf').content.startswith(b'%PDF')
        assert client.get('/api/history/not-an-id').status_code==404
        assert client.post('/api/history/import',json={},headers={'X-SourceLoop':'1'}).status_code in (404,405)
        assert client.post('/api/history/clear',headers={'X-SourceLoop':'1'}).json()['deleted']==1
        assert client.get('/api/history').json()['items']==[]

def test_completed_check_is_saved_locally(monkeypatch,configured,tmp_path):
    monkeypatch.setattr(sl,'ROOT',tmp_path)
    pipeline(monkeypatch,False)
    async def emit(*args): pass
    result=run(sl.run_check(TEXT,emit))
    path=tmp_path/'runs'/(result['run_id']+'.json')
    assert json.loads(path.read_text(encoding='utf-8'))['input']==TEXT
def test_no_key_and_offline(monkeypatch):
    monkeypatch.setenv('API_KEY','')
    with TestClient(sl.app) as c:
        assert c.get('/').status_code==200
        assert 'SourceLoop' in c.get('/').text
        assert 'test-not-real' not in c.get('/api/config').text
        assert c.get('/api/offline-example').json()['mode']=='synthetic_example'
        assert c.post('/api/check',json={'text':TEXT},headers={'X-SourceLoop':'1'}).status_code==503
def test_input_and_origin_guards(configured):
    with TestClient(sl.app) as c:
        assert c.post('/api/check',json={'text':TEXT}).status_code==403
        assert c.post('/api/check',json={'text':TEXT},headers={'X-SourceLoop':'1','Origin':'https://evil.example'}).status_code==403
        assert c.post('/api/check',json={'text':'short'},headers={'X-SourceLoop':'1'}).status_code==422
def test_ndjson_route(monkeypatch,configured):
    pipeline(monkeypatch,True)
    with TestClient(sl.app) as c:
        r=c.post('/api/check',json={'text':TEXT},headers={'X-SourceLoop':'1'})
        assert r.status_code==200
        rows=[json.loads(line) for line in r.text.splitlines()]
        assert rows[-1]['type']=='result'
        assert any(row.get('stage')=='cross' for row in rows)
        assert not sl.RUN_LOCK.locked()
def test_failure_releases_lock(monkeypatch,configured):
    async def fail(*a,**k): raise sl.ModelFailure('Invalid key')
    monkeypatch.setattr(sl,'call_model',fail)
    with TestClient(sl.app) as c:
        r=c.post('/api/check',json={'text':TEXT},headers={'X-SourceLoop':'1'})
        assert json.loads(r.text.splitlines()[-1])['type']=='error'
        assert not sl.RUN_LOCK.locked()
def mock_transport(monkeypatch,handler):
    real=httpx.AsyncClient
    monkeypatch.setattr(sl.httpx,'AsyncClient',lambda **kw:real(transport=httpx.MockTransport(handler),**kw))
def test_model_adapter(monkeypatch,configured):
    def handler(r):
        assert json.loads(r.content)['model']=='fixture-A'
        assert r.headers['authorization']=='Bearer test-not-real'
        return httpx.Response(200,json={'model':'returned','choices':[{'message':{'content':json.dumps({'assessments':[assessment()]})},'finish_reason':'stop'}],'usage':{'total_tokens':10}})
    mock_transport(monkeypatch,handler)
    usage=[]
    assert run(sl.call_model('A','Review.',{},sl.Review,usage)).assessments
    assert usage[0]['returned_model']=='returned'
def test_error_payload_private(monkeypatch,configured):
    mock_transport(monkeypatch,lambda r:httpx.Response(401,json={'error':'secret-key-echo'}))
    with pytest.raises(sl.ModelFailure) as e: run(sl.call_model('A','Review.',{},sl.Review,[]))
    assert 'Invalid API key' in str(e.value) and 'secret-key-echo' not in str(e.value)
def test_json_repair_once(monkeypatch,configured):
    seen=[]
    def handler(r):
        seen.append(r)
        content='bad json' if len(seen)==1 else json.dumps({'assessments':[assessment()]})
        return httpx.Response(200,json={'choices':[{'message':{'content':content},'finish_reason':'stop'}]})
    mock_transport(monkeypatch,handler)
    assert run(sl.call_model('A','Review.',{},sl.Review,[])).assessments
    assert len(seen)==2
def test_redirect_private_rejected(monkeypatch):
    seen=[]
    async def validate(url):
        seen.append(url)
        if '127.0.0.1' in url: raise ValueError('Private destination blocked')
    monkeypatch.setattr(sl,'validate_public_url',validate)
    mock_transport(monkeypatch,lambda r:httpx.Response(302,headers={'location':'http://127.0.0.1/secret'}))
    assert run(sl.fetch_source('S1','https://example.org'))['status']=='unavailable'
    assert len(seen)==2
def test_html_extract_and_truncate(monkeypatch):
    async def validate(url): pass
    monkeypatch.setattr(sl,'validate_public_url',validate)
    html='<html><title>Test</title><body><nav>REMOVE_NAV</nav><article>'+('Evidence sentence. '*1300)+'</article><script>REMOVE_SCRIPT</script></body></html>'
    mock_transport(monkeypatch,lambda r:httpx.Response(200,headers={'content-type':'text/html'},text=html))
    s=run(sl.fetch_source('S1','https://example.org'))
    assert s['status']=='retrieved' and s['truncated']
    assert len(s['text'])==sl.MAX_SOURCE_CHARS and 'REMOVE_' not in s['text']
@pytest.mark.parametrize('code,blocked',[(403,True),(429,True),(404,False)])
def test_blocked_source_message(monkeypatch,code,blocked):
    async def validate(url): pass
    monkeypatch.setattr(sl,'validate_public_url',validate)
    mock_transport(monkeypatch,lambda r:httpx.Response(code))
    s=run(sl.fetch_source('S1','https://example.org'))
    assert s['status']=='unavailable' and ('refused automated access' in s['error'])==blocked and str(code) in s['error']
def test_prompt_defines_label_rules():
    for text in ('partially_supported: the evidence supports the core claim','set needs_review to true','A date that conflicts','-> contradicted'):
        assert text in sl.BASE_PROMPT
PAGE='<html><title>Archived page</title><body><article>'+QUOTE+' '+('Context sentence. '*20)+'</article></body></html>'
def archive_handler(snapshot=True,seen=None):
    def handler(r):
        if seen is not None: seen.append(str(r.url))
        if r.url.host=='archive.org':
            closest={'available':True,'status':'200','timestamp':'20261022092641','url':'x'} if snapshot else None
            return httpx.Response(200,json={'archived_snapshots':{'closest':closest} if closest else {}})
        if r.url.host=='web.archive.org':
            assert '20261022092641id_/https://example.org/study' in str(r.url)
            return httpx.Response(200,headers={'content-type':'text/html'},text=PAGE)
        return httpx.Response(403)
    return handler
def test_blocked_source_uses_archive(monkeypatch):
    async def validate(url): pass
    monkeypatch.setattr(sl,'validate_public_url',validate)
    mock_transport(monkeypatch,archive_handler())
    s=run(sl.fetch_source('S1','https://example.org/study'))
    assert s['status']=='retrieved' and s['via']=='archive' and s['url']=='https://example.org/study'
    assert s['archived_at'].startswith('2026-10-22') and 'web.archive.org' in s['final_url'] and QUOTE in s['text']
    assert '403' in s['live_error']
def test_blocked_source_without_archive_copy(monkeypatch):
    async def validate(url): pass
    monkeypatch.setattr(sl,'validate_public_url',validate)
    mock_transport(monkeypatch,archive_handler(snapshot=False))
    s=run(sl.fetch_source('S1','https://example.org/study'))
    assert s['status']=='unavailable' and 'No Internet Archive copy' in s['error']
def test_broken_link_does_not_use_archive(monkeypatch):
    async def validate(url): pass
    monkeypatch.setattr(sl,'validate_public_url',validate)
    seen=[]
    mock_transport(monkeypatch,lambda r:(seen.append(str(r.url)),httpx.Response(404))[1])
    assert run(sl.fetch_source('S1','https://example.org/study'))['error']=='Source returned HTTP 404.'
    assert not any('archive.org' in u for u in seen)
def test_pasted_source_replaces_fetch(monkeypatch,configured):
    pipeline(monkeypatch,False)
    async def no_fetch(*a): raise AssertionError('pasted sources must not be fetched')
    monkeypatch.setattr(sl,'fetch_source',no_fetch)
    async def emit(*e): pass
    result=run(sl.run_check(TEXT,emit,{'https://example.org/study':'  '+QUOTE+'\n\n  Extra   text. ','https://other.example/x':QUOTE}))
    s=result['sources'][0]
    assert s['via']=='pasted' and s['status']=='retrieved' and s['text']==QUOTE+' Extra text.'
    assert any('pasted by the user' in w for w in result['warnings'])
    assert any('not among the checked sources' in w for w in result['warnings'])
    assert result['final']['assessments'][0]['evidence'][0]['quote_verified']
def test_source_texts_limits(configured):
    c=TestClient(sl.app)
    h={'X-SourceLoop':'1'}
    assert c.post('/api/check',json={'text':TEXT,'source_texts':{'https://example.org/study':'too short'}},headers=h).status_code==422
    many={f'https://example.org/{i}':QUOTE for i in range(6)}
    assert c.post('/api/check',json={'text':TEXT,'source_texts':many},headers=h).status_code==422
