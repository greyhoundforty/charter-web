import re
from pathlib import Path

import pytest
from fakes import FakeTracker

from app import Settings, create_app

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def web(tmp_path):
    app = create_app(Settings(tmp_path / 'data'), FakeTracker())
    app.testing = True
    return app.test_client()


@pytest.fixture
def pid(web):
    return web.post('/new', data={'name': 'Norton Publishing', 'new_tag': 'powervs'}).location.rsplit('/', 1)[-1]


def header(web, pid):
    page = web.get(f'/p/{pid}').get_data(as_text=True)
    return page, re.search(r'<div class="project-head">(.*?)\n</div>\n<section', page, re.S).group(1)


def test_tags_sit_next_to_the_project_name(web, pid):
    page, head = header(web, pid)
    assert '<h1>Norton Publishing</h1>' in head and 'class="taglist"' in head and 'powervs' in head
    assert 'Resource tags' not in page


def test_plus_button_adds_a_new_tag(web, pid):
    _, head = header(web, pid)
    assert 'aria-label="Add a tag"' in head and f'/p/{pid}/tags/add' in head
    assert web.post(f'/p/{pid}/tags/add', data={'new_tag': ' Cloud  Pak '}).status_code == 302
    page, head = header(web, pid)
    assert 'cloud pak' in head and 'powervs' in head                      # added, nothing removed
    assert 'cloud pak' in web.get('/tags').get_data(as_text=True)         # and it is in the shared directory


def test_plus_button_can_pick_an_existing_tag_and_ignores_repeats(web, pid):
    other = web.post('/new', data={'name': 'Other', 'new_tag': 'vpc'}).location.rsplit('/', 1)[-1]
    web.post(f'/p/{pid}/tags/add', data={'tag': 'vpc'})
    web.post(f'/p/{pid}/tags/add', data={'tag': 'vpc'})
    web.post(f'/p/{pid}/tags/add', data={'new_tag': 'POWERVS'})
    assert header(web, pid)[1].count('>vpc ') == 1 and header(web, pid)[1].count('>powervs ') == 1
    assert 'vpc' in header(web, other)[1]


def test_add_tag_rejects_blank_long_and_unknown_project(web, pid):
    assert web.post(f'/p/{pid}/tags/add', data={'new_tag': '  '}).status_code == 400
    assert web.post(f'/p/{pid}/tags/add', data={'new_tag': 'x' * 65}).status_code == 400
    assert web.post(f'/p/{pid}/tags/add', data={'tag': 'not-in-the-directory'}).status_code == 400
    assert web.post('/p/nope-12345678/tags/add', data={'new_tag': 'a'}).status_code == 404
    assert web.post(f'/p/{pid}/tags/add', data={'new_tag': 'a'},
                    headers={'Origin': 'https://evil.example'}).status_code == 403


def test_edit_tags_page_is_still_reachable(web, pid):
    _, head = header(web, pid)
    assert f'/p/{pid}/tags' in head and 'Manage tags' in head
    assert web.get(f'/p/{pid}/tags').status_code == 200


def test_trash_icon_replaces_the_delete_panel(web, pid):
    page, head = header(web, pid)
    assert f'href="/p/{pid}/delete"' in head and 'aria-label="Delete project"' in head and 'trash-can.svg' in head
    assert 'Delete this project' not in page and 'danger-zone' not in page.split('class="project-head"', 1)[1]
    assert 'Delete “Norton Publishing”?' in web.get(f'/p/{pid}/delete').get_data(as_text=True)


def test_trash_icon_file_is_shipped():
    svg = (ROOT / 'static/icons/trash-can.svg').read_text()
    assert svg.startswith('<svg') and 'viewBox="0 0 32 32"' in svg
