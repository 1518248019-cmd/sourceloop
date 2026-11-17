"""Tests for the v0.4 changes: PDF sources, source kinds, caching, admission control and the baseline."""
import asyncio
import io
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

import app as sl
from source_types import source_kind
from test_app import TEXT, QUOTE, claim, assessment, configured, mock_transport, pipeline  # noqa: F401


def run(c):
    return asyncio.run(c)


def make_pdf(text: str, title: str = "Fixture paper") -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer)
    pdf.setTitle(title)
    y = 800
    for start in range(0, len(text), 90):
        pdf.drawString(40, y, text[start:start + 90])
        y -= 14
    pdf.save()
    return buffer.getvalue()


@pytest.fixture
def public(monkeypatch):
    async def validate(url):
        pass
    monkeypatch.setattr(sl, 'validate_public_url', validate)


def test_pdf_source_is_read(monkeypatch, public):
    body = QUOTE + ' ' + 'Methods and results are described in this section. ' * 6
    mock_transport(monkeypatch, lambda r: httpx.Response(200, headers={'content-type': 'application/pdf'}, content=make_pdf(body)))
    s = run(sl.fetch_source('S1', 'https://arxiv.org/pdf/1706.03762'))
    assert s['status'] == 'retrieved' and s['format'] == 'pdf' and s['kind'] == 'academic'
    assert s['title'] == 'Fixture paper' and 'observational study cannot establish causation' in s['text']


def test_pdf_served_as_octet_stream(monkeypatch, public):
    body = 'Annual revenue grew in the fiscal year according to this report. ' * 5
    mock_transport(monkeypatch, lambda r: httpx.Response(200, headers={'content-type': 'application/octet-stream'}, content=make_pdf(body)))
    assert run(sl.fetch_source('S1', 'https://example.com/report.pdf'))['format'] == 'pdf'


def test_broken_pdf_reports_error(monkeypatch, public):
    mock_transport(monkeypatch, lambda r: httpx.Response(200, headers={'content-type': 'application/pdf'}, content=b'%PDF-1.4 broken'))
    s = run(sl.fetch_source('S1', 'https://example.org/a.pdf'))
    assert s['status'] == 'unavailable' and 'PDF' in s['error']


def test_unsupported_file_type(monkeypatch, public):
    mock_transport(monkeypatch, lambda r: httpx.Response(200, headers={'content-type': 'image/png'}, content=b'png'))
    assert 'unsupported' in run(sl.fetch_source('S1', 'https://example.org/x.png'))['error']


@pytest.mark.parametrize('url,kind', [
    ('https://arxiv.org/abs/1706.03762', 'academic'),
    ('https://www.nature.com/articles/s41586-021-03819-2', 'academic'),
    ('https://pubmed.ncbi.nlm.nih.gov/123/', 'academic'),
    ('https://cs.stanford.edu/paper', 'academic'),
    ('https://www.apple.com/newsroom/2024/01/x/', 'company'),
    ('https://investor.nvidia.com/news', 'company'),
    ('https://www.sec.gov/Archives/edgar/data/320193/x.htm', 'company'),
    ('https://www.microsoft.com/', 'company'),
    ('https://www.reuters.com/technology/x', 'news'),
    ('https://www.cdc.gov/flu/', 'government'),
    ('https://www.who.int/news', 'government'),
    ('https://en.wikipedia.org/wiki/Coffee', 'web'),
])
def test_source_kind(url, kind):
    assert source_kind(url) == kind


def test_retrieved_source_is_cached(monkeypatch, public):
    hits = []
    page = '<html><title>T</title><body><article>' + QUOTE + ' ' + 'Context sentence. ' * 20 + '</article></body></html>'

    def handler(r):
        hits.append(r.url)
        return httpx.Response(200, headers={'content-type': 'text/html'}, text=page)
    mock_transport(monkeypatch, handler)
    first = run(sl.fetch_source('S1', 'https://example.org/p'))
    second = run(sl.fetch_source('S3', 'https://example.org/p'))
    assert len(hits) == 1 and second['cached'] and second['id'] == 'S3' and second['text'] == first['text']


def test_failed_source_is_not_cached(monkeypatch, public):
    hits = []
    mock_transport(monkeypatch, lambda r: hits.append(1) or httpx.Response(404))
    run(sl.fetch_source('S1', 'https://example.org/gone'))
    run(sl.fetch_source('S1', 'https://example.org/gone'))
    assert len(hits) == 2


def test_cache_expires(monkeypatch, public):
    monkeypatch.setenv('SOURCE_CACHE_SECONDS', '0')
    sl.SOURCE_CACHE['https://example.org/old'] = (0, {'url': 'https://example.org/old', 'status': 'retrieved'})
    assert sl.cached_source('S1', 'https://example.org/old') is None


def test_server_full_returns_429(configured, monkeypatch):
    monkeypatch.setenv('MAX_CONCURRENT_CHECKS', '2')
    sl.ACTIVE['checks'] = 2
    with TestClient(sl.app) as c:
        r = c.post('/api/check', json={'text': TEXT}, headers={'X-SourceLoop': '1'})
    assert r.status_code == 429 and 'busy' in r.json()['detail']
    sl.ACTIVE['checks'] = 0


def test_hourly_limit_per_user(configured, monkeypatch):
    monkeypatch.setenv('CHECKS_PER_HOUR_PER_USER', '2')
    pipeline(monkeypatch, False)
    with TestClient(sl.app) as c:
        codes = [c.post('/api/check', json={'text': TEXT}, headers={'X-SourceLoop': '1'}).status_code for _ in range(3)]
    assert codes == [200, 200, 429] and sl.ACTIVE['checks'] == 0


def test_daily_budget(configured, monkeypatch):
    monkeypatch.setenv('CHECKS_PER_DAY', '1')
    pipeline(monkeypatch, False)
    with TestClient(sl.app) as c:
        assert c.post('/api/check', json={'text': TEXT}, headers={'X-SourceLoop': '1'}).status_code == 200
        r = c.post('/api/check', json={'text': TEXT}, headers={'X-SourceLoop': '1'})
    assert r.status_code == 429 and 'budget' in r.json()['detail']


def test_forwarded_client_only_when_trusted(monkeypatch):
    class Req:
        headers = {'x-forwarded-for': '9.9.9.9, 10.0.0.1'}
        client = type('C', (), {'host': '10.0.0.1'})()
    assert sl.client_id(Req()) == '10.0.0.1'
    monkeypatch.setenv('TRUST_PROXY', 'true')
    assert sl.client_id(Req()) == '9.9.9.9'


def test_baseline_uses_one_reviewer(monkeypatch, configured):
    roles = []

    async def model(role, task, data, schema, usage):
        roles.append(role)
        if schema is sl.Extraction:
            return sl.Extraction(claims=[claim()])
        return sl.Review(assessments=[assessment('supported')])

    async def source(source_id, url):
        return {'id': source_id, 'url': url, 'title': 'Fixture', 'status': 'retrieved', 'via': 'live',
                'text': QUOTE, 'truncated': False, 'error': ''}
    monkeypatch.setattr(sl, 'call_model', model)
    monkeypatch.setattr(sl, 'fetch_source', source)
    result = run(sl.run_baseline(TEXT))
    assert roles == ['A', 'A'] and result['mode'] == 'baseline'
    assert result['final']['assessments'][0]['verdict'] == 'supported'


def test_run_check_can_skip_saving(monkeypatch, configured, tmp_path):
    pipeline(monkeypatch, False)

    async def emit(*a, **k):
        pass
    result = run(sl.run_check(TEXT, emit, save=False))
    assert result['history_saved'] is False and not (tmp_path / 'runs').exists()


def test_eval_and_health_endpoints(monkeypatch, tmp_path):
    monkeypatch.setattr(sl, 'ROOT', tmp_path)
    with TestClient(sl.app) as c:
        assert c.get('/api/eval').json() == {'available': False}
        (tmp_path / 'eval' / 'results').mkdir(parents=True)
        (tmp_path / 'eval' / 'results' / 'latest.json').write_text(json.dumps({'cases': 3}))
        assert c.get('/api/eval').json() == {'available': True, 'cases': 3}
        assert c.get('/api/health').json()['ok'] is True


def test_pubmed_reads_official_abstract(monkeypatch, public):
    seen = []
    abstract = '1. N Engl J Med. 2020. Clinical Characteristics. ' + 'We extracted data on 1099 patients. ' * 8

    def handler(r):
        seen.append(str(r.url))
        return httpx.Response(200, headers={'content-type': 'text/plain'}, text=abstract)
    mock_transport(monkeypatch, handler)
    s = run(sl.fetch_source('S1', 'https://pubmed.ncbi.nlm.nih.gov/32109013/'))
    assert s['status'] == 'retrieved' and 'eutils.ncbi.nlm.nih.gov' in seen[0] and 'id=32109013' in seen[0]
    assert s['url'] == s['final_url'] == 'https://pubmed.ncbi.nlm.nih.gov/32109013/' and s['read_via_api']
    assert sl.official_text_endpoint('https://pubmed.ncbi.nlm.nih.gov/?term=coffee') is None


def test_history_is_private_per_browser(monkeypatch, configured, tmp_path):
    monkeypatch.setenv('HISTORY_SCOPE', 'per_browser')
    pipeline(monkeypatch, False)
    with TestClient(sl.app) as alice, TestClient(sl.app) as bob:
        alice.post('/api/check', json={'text': TEXT}, headers={'X-SourceLoop': '1'})
        mine = alice.get('/api/history').json()['items']
        assert len(mine) == 1
        run_id = mine[0]['run_id']
        assert bob.get('/api/history').json()['items'] == []
        assert bob.get('/api/history/' + run_id).status_code == 404
        assert bob.get(f'/api/history/{run_id}/export/md').status_code == 404
        assert bob.post('/api/history/clear', headers={'X-SourceLoop': '1'}).json()['deleted'] == 0
        assert alice.get('/api/history/' + run_id).status_code == 200


def test_shared_history_is_default(monkeypatch, configured):
    pipeline(monkeypatch, False)
    with TestClient(sl.app) as alice, TestClient(sl.app) as bob:
        alice.post('/api/check', json={'text': TEXT}, headers={'X-SourceLoop': '1'})
        assert len(bob.get('/api/history').json()['items']) == 1


def test_same_host_origin_allowed_behind_https_proxy(configured, monkeypatch):
    pipeline(monkeypatch, False)
    with TestClient(sl.app) as c:
        r = c.post('/api/check', json={'text': TEXT}, headers={'X-SourceLoop': '1', 'Origin': 'https://testserver'})
    assert r.status_code == 200
