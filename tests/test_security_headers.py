import io

import pytest
from fakes import FakeTracker

from app import Settings, create_app
from web import SECURITY_HEADERS

EXPECTED = {'X-Frame-Options': 'DENY', 'Content-Security-Policy': "frame-ancestors 'none'",
            'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'same-origin'}


@pytest.fixture
def app(tmp_path):
    app = create_app(Settings(tmp_path, background_sync=False), tracker=FakeTracker())
    app.testing = True
    return app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def pid(client):
    return client.post('/new', data={'name': 'Acme'}).location.rsplit('/', 1)[-1]


def assert_hardened(response):
    for name, value in EXPECTED.items():
        assert response.headers.get(name) == value, (name, response.headers.get(name))


def test_the_policy_is_what_we_expect():
    assert SECURITY_HEADERS == EXPECTED


@pytest.mark.parametrize('path', [
    '/', '/tags', '/issues', '/issues?partial=1', '/new', '/static/style.css', '/static/issue-refresh.js',
    '/static/icons/folder.svg',
])
def test_pages_and_static_files_are_hardened(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert_hardened(response)


def test_every_project_page_including_the_delete_confirmation_is_hardened(client, pid):
    for url in (f'/p/{pid}', f'/p/{pid}?tab=documents', f'/p/{pid}?tab=tasks', f'/p/{pid}?tab=engagements',
                f'/p/{pid}/links', f'/p/{pid}/tags', f'/p/{pid}/note', f'/p/{pid}/delete'):
        response = client.get(url)
        assert response.status_code == 200, url
        assert_hardened(response)


def test_error_pages_and_refusals_are_hardened_too(client, pid):
    assert_hardened(client.get('/nope'))                                            # 404
    assert_hardened(client.get('/p/Bad_Slug'))                                      # 404 from the converter
    assert_hardened(client.get('/', headers={'Host': 'evil.example'}))              # 403 from the host check
    assert_hardened(client.post('/new', data={'name': 'x'}, headers={'Origin': 'https://evil.example'}))   # 403
    assert_hardened(client.post('/new', data={'name': ''}))                          # 400 validation
    assert_hardened(client.post(f'/p/{pid}/delete', data={}, follow_redirects=False))   # the 302 after deleting
    assert_hardened(client.get(f'/p/{pid}/delete'))                                  # 404: it is gone


def test_redirects_are_hardened(client):
    response = client.post('/new', data={'name': 'Another'})
    assert response.status_code == 302
    assert_hardened(response)


def test_downloads_are_hardened_and_are_attachments(client, pid):
    client.post(f'/p/{pid}/docs', data={'file': (io.BytesIO(b'<script>alert(1)</script>'), 'page.html')})
    response = client.get(f'/p/{pid}/docs/page.html')
    assert response.status_code == 200
    assert_hardened(response)
    assert response.headers['Content-Disposition'].startswith('attachment')


def test_a_view_can_still_set_its_own_value(app):
    @app.get('/custom')
    def custom():
        return 'ok', 200, {'X-Frame-Options': 'SAMEORIGIN'}
    response = app.test_client().get('/custom')
    assert response.headers['X-Frame-Options'] == 'SAMEORIGIN'                 # setdefault, not overwrite
    assert response.headers['X-Content-Type-Options'] == 'nosniff'


def test_each_header_appears_once(client):
    response = client.get('/')
    for name in EXPECTED:
        assert len(response.headers.getlist(name)) == 1
