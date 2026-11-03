import capture

ANSWER = 'Coffee drinkers lived longer in one cohort study, but it cannot show causation.'
def test_html_keeps_hidden_citation_links():
    html = f'<div><p>{ANSWER} <a href="https://example.org/study?utm_source=chatgpt.com">example.org</a></p><button>Copy</button></div>'
    text = capture.html_to_text(html)
    assert ANSWER in text and '(https://example.org/study?utm_source=chatgpt.com)' in text and 'Copy' not in text
def test_html_does_not_repeat_visible_links():
    assert capture.html_to_text('<p>See <a href="https://example.org/a">https://example.org/a</a></p>') == 'See https://example.org/a'
def test_html_ignores_non_web_links():
    assert capture.html_to_text('<p><a href="#note">note</a> and <a href="mailto:x@example.org">mail</a></p>') == 'note and mail'
def test_clipboard_prefers_flavour_with_more_links():
    html = '<p>Claim <a href="https://example.org/s1">[1]</a></p>'
    assert capture.clipboard_payload('Claim [1]', html)['links'] == 1
    markdown = 'Claim [1](https://example.org/s1) and [2](https://example.org/s2)'
    picked = capture.clipboard_payload(markdown, html)
    assert picked['text'] == markdown and picked['links'] == 2
def test_payload_limits_and_answer_heuristic():
    big = capture.payload('x' * 13000, 'clipboard')
    assert len(big['text']) == capture.MAX_CHARS and big['truncated'] and big['looks_like_answer']
    assert not capture.payload('hunter2', 'clipboard')['looks_like_answer']
    assert capture.payload('Short claim https://example.org', 'clipboard')['looks_like_answer']
def test_ocr_lines_rebuild_rows_and_paragraphs():
    lines = [('second para', 0.1, 0.30, 0.03), ('first line', 0.1, 0.10, 0.03), ('wrapped', 0.1, 0.135, 0.03),
             ('(right)', 0.5, 0.101, 0.03)]
    assert capture.lines_to_text(lines) == 'first line (right)\nwrapped\n\nsecond para'
def test_unsafe_eval_only_on_widget_page():
    from fastapi.testclient import TestClient
    import app as sl
    client = TestClient(sl.app)
    assert "'unsafe-eval'" in client.get('/?widget=1').headers['content-security-policy']
    for path in ('/', '/app.js', '/api/config?widget=1'):
        assert "'unsafe-eval'" not in client.get(path).headers['content-security-policy']
