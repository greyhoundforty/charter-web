import re

import pytest
from fakes import FakeTracker

from app import Settings, create_app


@pytest.fixture
def web(tmp_path):
    app = create_app(Settings(tmp_path / 'data'), FakeTracker())
    app.testing = True
    return app.test_client()


def page(web):
    return web.get('/tags').get_data(as_text=True)


def test_empty_directory_says_so_and_still_offers_add(web):
    html = page(web)
    assert 'No tags yet' in html and 'Add tag' in html


def test_each_tag_is_one_compact_row_and_forms_start_closed(web):
    web.post('/tags', data={'tag': 'powervs', 'url': ''})
    web.post('/tags', data={'tag': 'vpc', 'url': 'https://example.org/vpc'})
    html = page(web)
    assert html.count('class="tagrow"') == 2 and 'Documentation URL</label>' not in html
    assert re.findall(r'<details[^>]*>', html) == ['<details class="addtag-page">'] + ['<details class="tagedit">'] * 2
    assert '<details open' not in html                                   # nothing is expanded by default
    assert 'example.org/vpc' in html and 'cloud.ibm.com/docs/search?q=powervs' in html


def test_long_urls_are_shortened_to_read_but_kept_in_full_in_the_link(web):
    url = 'https://example.org/docs/' + 'a' * 120
    web.post('/tags', data={'tag': 'long', 'url': url})
    html = page(web)
    assert f'href="{url}"' in html and f'>{url[8:]}' not in html


def test_edit_and_add_still_work_from_the_compact_page(web):
    web.post('/tags', data={'tag': 'gpu', 'url': ''})
    assert web.post('/tags', data={'tag': 'gpu', 'url': 'https://example.org/gpu', 'action': 'edit'}).status_code == 302
    assert 'example.org/gpu' in page(web)
    assert web.post('/tags', data={'tag': 'gpu', 'url': ''}).status_code == 409        # a duplicate add still refuses


def test_tag_names_and_urls_are_escaped(web):
    web.post('/tags', data={'tag': '<b>x</b>', 'url': 'https://example.org/?q="><script>'})
    html = page(web)
    assert '<b>x</b>' not in html and '<script>' not in html
