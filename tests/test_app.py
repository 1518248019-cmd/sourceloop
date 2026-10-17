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
def configured(monkeypatch):
    monkeypatch.setenv('API_KEY','test-not-real')
    monkeypatch.setenv('API_BASE_URL','https://api.example.com/v1')
    monkeypatch.setenv('SAVE_RUNS','false')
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
@pytest.mark.parametrize('field,value',[('original_quote','Invented sentence'),('source_ids',['S999'])])
def test_extraction_grounding(field,value):
    c={**claim(),field:value}
    with pytest.raises(sl.ModelFailure): sl.validate_extraction(sl.Extraction(claims=[c]),TEXT,{'S1'})
@pytest.mark.parametrize('url',['http://127.0.0.1','http://169.254.169.254/latest/meta-data','http://[::1]/','file:///etc/passwd','https://example.org:8000','http://user:secret@example.org'])
def test_private_and_invalid_urls_blocked(url):
    with pytest.raises(ValueError): run(sl.validate_public_url(url))
def test_url_parsing():
    assert sl.extract_urls('[link](https://example.org/a). https://example.org/a')==['https://example.org/a']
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
