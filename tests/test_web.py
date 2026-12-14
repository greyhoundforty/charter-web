import re
from pathlib import Path

import pytest
from fakes import FakeTracker

from app import Settings, create_app

TEMPLATES = Path(__file__).resolve().parents[1] / 'templates'


@pytest.fixture
def tracker():
    return FakeTracker()


@pytest.fixture
def app(tmp_path, tracker):
    app = create_app(Settings(tmp_path, background_sync=False), tracker=tracker)
    app.testing = True
    return app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def pid(client):
    return client.post('/new', data={'name': 'Acme'}).location.rsplit('/', 1)[-1]


def test_every_endpoint_used_by_a_template_exists(app):
    endpoints = set(app.view_functions)
    used = {name for f in TEMPLATES.glob('*.html') for name in re.findall(r"url_for\('([\w.]+)'", f.read_text())}
    assert {name for name in used - endpoints if not name.startswith('auth.')} == set()   # auth.* is hosted-mode only


def test_endpoints_are_grouped_by_blueprint(app):
    assert {name.split('.')[0] for name in app.view_functions} - {'static'} == {
        'projects', 'tags', 'notes', 'docs', 'issues', 'meetings', 'imports'}


def test_pages_render_with_shared_macros(client, pid):
    client.post(f'/p/{pid}/links', data={'IBM Sales Cloud': 'https://example.org/s'})
    client.post(f'/p/{pid}/tags', data={'new_tag': 'powervs'})
    home = client.get('/').get_data(as_text=True)
    assert 'class="icon"' in home and 'https://example.org/s' in client.get(f'/p/{pid}').get_data(as_text=True)
    assert 'powervs' in home
    for url in (f'/p/{pid}?tab=tasks', f'/p/{pid}?tab=documents', f'/p/{pid}/links', f'/p/{pid}/tags', '/new',
                '/tags', '/tasks', f'/p/{pid}/note'):
        assert client.get(url).status_code == 200, url


@pytest.mark.parametrize('url, current', [('/', 'Projects'), ('/p/{pid}', 'Projects'), ('/tasks', 'Task Dashboard'),
                                          ('/tags', 'Tag directory'), ('/nope', 'Projects')])
def test_navigation_marks_the_current_section(client, pid, url, current):
    page = client.get(url.format(pid=pid)).get_data(as_text=True)
    marked = re.findall(r'<a href="[^"]*"\s+aria-current="page">(?:<span[^>]*></span>)?\s*([^<]+)</a>', page)
    assert [m.strip() for m in marked] == [current]


def add_issue(client, tracker, pid):
    client.post('/tasks/new', data={'project': pid, 'title': 'Schedule review', 'priority': '1'})


def test_partial_returns_only_count_and_results(client, tracker, pid):
    add_issue(client, tracker, pid)
    partial = client.get('/tasks?partial=1').get_data(as_text=True)
    assert '<html' not in partial and '<nav' not in partial
    assert 'id="issue-count"' in partial and 'id="issue-results"' in partial and 'Schedule review' in partial


def test_partial_matches_the_full_page_and_honours_filters(client, tracker, pid):
    add_issue(client, tracker, pid)
    full = client.get('/tasks').get_data(as_text=True)
    partial = client.get('/tasks?partial=1').get_data(as_text=True)
    block = re.search(r'<div id="issue-results">.*?</table></div>', partial, re.S).group(0)
    assert block in full
    assert re.search(r'id="issue-count">1<', partial) and re.search(r'id="issue-count">1<', full)
    closed = client.get('/tasks?partial=1&status=closed').get_data(as_text=True)
    assert re.search(r'id="issue-count">0<', closed) and 'Schedule review' not in closed


def test_full_page_still_has_composers_sync_form_and_script(client, pid):
    page = client.get('/tasks').get_data(as_text=True)
    assert 'Ask Bob' not in page and 'New task' in page and 'Sync now' in page and 'issue-refresh.js' in page
    assert 'style="white-space' not in client.get('/tasks').get_data(as_text=True)


def test_refresh_script_asks_for_the_partial():
    js = (Path(__file__).resolve().parents[1] / 'static/issue-refresh.js').read_text()
    assert "searchParams.set('partial', '1')" in js


@pytest.mark.parametrize('value', ['0', 'false', ''])
def test_partial_requires_the_value_one(client, pid, value):
    page = client.get('/tasks', query_string={'partial': value}).get_data(as_text=True)
    assert '<html' in page


def test_note_pages_render_new_and_existing(client, pid, app):
    assert client.get(f'/p/{pid}/note').status_code == 200
    client.post(f'/p/{pid}/note', data={'title': 'Kickoff', 'body': '**Hello** <b>raw</b>'})
    note_id = next((app.config['CHARTER'].data_dir / pid / 'notes').glob('*.md')).stem
    page = client.get(f'/p/{pid}/note/{note_id}').get_data(as_text=True)
    assert 'Kickoff' in page and 'Hello' in page
    shown = client.get(f'/p/{pid}').get_data(as_text=True)
    assert '<strong>Hello</strong>' in shown and '<b>raw</b>' not in shown     # Markdown on, raw HTML off


def test_note_header_stays_a_well_formed_html_comment_whatever_the_title(client, pid, app):
    title = 'a --> b <!-- c'
    client.post(f'/p/{pid}/note', data={'title': title, 'body': 'visible body'})
    file = next((app.config['CHARTER'].data_dir / pid / 'notes').glob('*.md'))
    header, body = file.read_text().split('\n\n', 1)
    assert header.startswith('<!-- ') and header.endswith(' -->') and header.count('-->') == 1
    assert body == 'visible body'
    from notes import read_note
    assert read_note(file)['title'] == title                       # the escape round-trips
    shown = client.get(f'/p/{pid}').get_data(as_text=True)
    assert 'a --&gt; b' in shown and 'visible body' in shown


def test_dashboard_moved_to_tasks_and_the_old_address_redirects(client):
    assert client.get('/tasks').status_code == 200
    old = client.get('/issues')
    assert old.status_code == 301 and old.headers['Location'] == '/tasks'
    kept = client.get('/issues?project=acme&status=closed&partial=1')
    assert kept.status_code == 301 and kept.headers['Location'] == '/tasks?project=acme&status=closed&partial=1'
    assert client.get('/issues/anything').status_code == 404


def test_pages_say_tasks_not_issues(client, pid):
    for url in ('/tasks', '/', f'/p/{pid}', f'/p/{pid}?tab=tasks', f'/p/{pid}/delete', '/tags'):
        page = client.get(url).get_data(as_text=True)
        visible = re.sub(r'<script.*?</script>|<[^>]+>|{.*?}', ' ', page, flags=re.S)
        assert 'issue' not in visible.casefold(), url
    assert 'Task Dashboard' in client.get('/tasks').get_data(as_text=True)
