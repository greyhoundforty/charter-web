import json

import pytest
from fakes import FakeTracker

from app import Settings, create_app


@pytest.fixture
def data(tmp_path):
    return tmp_path / 'data'


@pytest.fixture
def web(data):
    data.mkdir()
    app = create_app(Settings(data), FakeTracker())
    app.testing = True
    return app.test_client()


def write(data, content):
    (data / 'quick-links.json').write_text(content if isinstance(content, str) else json.dumps(content))


def sidebar(web, url='/'):
    page = web.get(url).get_data(as_text=True)
    return page.split('<nav', 1)[1].split('</nav>', 1)[0]


def test_no_file_means_no_section(web):
    assert 'Quick links' not in sidebar(web)


def test_links_appear_in_the_sidebar_in_order_and_open_in_a_new_tab(web, data):
    write(data, [{'label': 'W3', 'url': 'https://w3.example.org/'},
                 {'label': 'Cloud Docs', 'url': 'https://docs.example.org/x?a=1&b=2'}])
    nav = sidebar(web)
    assert 'Quick links' in nav
    assert nav.index('W3') < nav.index('Cloud Docs')
    assert 'href="https://w3.example.org/"' in nav and 'target="_blank"' in nav and 'rel="noopener noreferrer"' in nav
    assert 'a=1&amp;b=2' in nav


@pytest.mark.parametrize('url', ['/', '/tasks', '/tags', '/new'])
def test_every_page_has_them(web, data, url):
    write(data, [{'label': 'W3', 'url': 'https://w3.example.org/'}])
    assert 'https://w3.example.org/' in sidebar(web, url)


def test_project_pages_have_them_too(web, data):
    pid = web.post('/new', data={'name': 'Acme'}).location.rsplit('/', 1)[-1]
    write(data, [{'label': 'W3', 'url': 'https://w3.example.org/'}])
    assert 'https://w3.example.org/' in sidebar(web, f'/p/{pid}')


def test_labels_are_escaped(web, data):
    write(data, [{'label': '<script>alert(1)</script>', 'url': 'https://w3.example.org/'}])
    nav = sidebar(web)
    assert '<script>alert' not in nav and '&lt;script&gt;' in nav


@pytest.mark.parametrize('bad', [
    'not json', '{"label": "x"}', '"a string"', '42', 'null', '[1, "two", null]',
    '[{"label": "x"}]', '[{"url": "https://w3.example.org/"}]', '[{"label": "", "url": "https://w3.example.org/"}]',
    '[{"label": "x", "url": 5}]', '[{"label": 5, "url": "https://w3.example.org/"}]',
])
def test_a_damaged_file_never_breaks_a_page(web, data, bad):
    write(data, bad)
    assert web.get('/').status_code == 200
    assert 'Quick links' not in sidebar(web)


@pytest.mark.parametrize('url', ['javascript:alert(1)', 'data:text/html,x', 'ftp://example.org/', '//example.org/',
                                 '/relative', 'https://', 'https://a b.example.org/',
                                 'https://x.example.org/\nHost: evil'])
def test_unsafe_or_unusable_addresses_are_skipped(web, data, url):
    write(data, [{'label': 'Bad', 'url': url}, {'label': 'Good', 'url': 'https://w3.example.org/'}])
    nav = sidebar(web)
    assert 'Bad' not in nav and 'Good' in nav


def test_long_labels_and_many_links_are_limited(web, data):
    write(data, [{'label': f'L{i}', 'url': f'https://w3.example.org/{i}'} for i in range(40)]
          + [{'label': 'x' * 500, 'url': 'https://w3.example.org/long'}])
    nav = sidebar(web)
    assert nav.count('target="_blank"') == 20 and 'L19' in nav and 'L20' not in nav
    write(data, [{'label': 'x' * 500, 'url': 'https://w3.example.org/long'}])
    assert 'x' * 61 not in sidebar(web)
