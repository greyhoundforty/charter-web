import io
import json
import re

import pytest
from export_bundle import bundle, project
from fakes import FakeTracker
from test_import_runner import FailingImport

from app import Settings, create_app
from web.imports import BATCH


@pytest.fixture
def make(tmp_path):
    def build(tracker=None):
        app = create_app(Settings(tmp_path / 'data'), tracker or FakeTracker())
        app.testing = True
        return app
    return build


@pytest.fixture
def app(make):
    return make()


@pytest.fixture
def web(app):
    return app.test_client()


def upload(web, data, name='export.json'):
    return web.post('/import', data={'file': (io.BytesIO(data), name)}, content_type='multipart/form-data')


def stage(web, *projects):
    response = upload(web, bundle(*projects))
    assert response.status_code == 302, response.get_data(as_text=True)[:300]
    return response.headers['Location']


def names(web):
    page = web.get('/').get_data(as_text=True)
    return sorted(re.findall(r'class="cardname"[^>]*title="([^"]*)"', page))


def staged_files(app):
    folder = app.config['CHARTER'].data_dir / '.imports'
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_projects_page_has_an_import_button(web):
    page = web.get('/').get_data(as_text=True)
    assert 'href="/import"' in page and 'Import' in page.split('href="/import"', 1)[1][:80]


def test_import_page_explains_where_the_file_comes_from(web):
    page = web.get('/import').get_data(as_text=True)
    assert web.get('/import').status_code == 200
    assert 'Charter for macOS' in page and 'Export Projects' in page and 'JSON' in page and 'type="file"' in page


def test_upload_stages_and_shows_the_preview(web, app):
    web.post('/new', data={'name': 'Acme Corp'})
    location = stage(web, project('Acme Corp'), project('Globex'), project(name=''))
    assert re.fullmatch(r'/import/[0-9a-f]{32}', location)
    page = web.get(location).get_data(as_text=True)
    assert 'Globex' in page and 'Already exists' in page and 'The project has no name.' in page
    boxes = re.findall(r'<input type="checkbox" name="project" value="(\d)"([^>]*)>', page)
    state = {value: ('checked' in rest, 'disabled' in rest) for value, rest in boxes}
    assert state['0'] == (False, False)             # a duplicate: unticked
    assert state['1'] == (True, False)              # a new project: ticked
    assert state['2'][1] is True                    # a problem: cannot be ticked
    assert '2 notes' in page and '3 tasks' in page and '2 meetings' in page and len(staged_files(app)) == 1


def test_warnings_are_shown_in_the_preview(web):
    location = stage(web, project('Acme', iscOpportunityLink='javascript:alert(1)'))
    assert 'IBM Sales Cloud' in web.get(location).get_data(as_text=True)


@pytest.mark.parametrize('data, message', [
    (b'{oops', 'not valid JSON'),
    (json.dumps(dict(exportVersion='9', projects=[])).encode(), 'version'),
    (b'', 'not valid JSON'),
    (b'\xff\xfe', 'UTF-8'),
])
def test_bad_files_show_the_reason_and_stage_nothing(web, app, data, message):
    response = upload(web, data)
    assert response.status_code == 400 and message in response.get_data(as_text=True)
    assert staged_files(app) == []


def test_no_file_is_a_clear_error(web):
    response = web.post('/import', data={}, content_type='multipart/form-data')
    assert response.status_code == 400 and 'Choose' in response.get_data(as_text=True)


def test_confirm_imports_ticked_projects_and_links_to_them(web):
    location = stage(web, project('Acme Corp'), project('Globex'))
    response = web.post(location, data={'project': ['1']})
    page = response.get_data(as_text=True)
    assert response.status_code == 200 and '1 of 1 project created' in page
    assert re.search(r'href="/p/globex-[0-9a-f]{8}">Globex</a>', page) and 'Acme Corp' not in page
    assert names(web) == ['Globex']


def test_the_result_lists_counts_and_warnings(web):
    location = stage(web, project('Acme', iscOpportunityLink='javascript:alert(1)'))
    page = web.post(location, data={'project': ['0']}).get_data(as_text=True)
    assert 'IBM Sales Cloud' in page and re.search(r'3 notes', page) and re.search(r'5 tasks', page)


def test_duplicates_are_renamed_when_chosen(web):
    web.post('/new', data={'name': 'Acme Corp'})
    location = stage(web, project('Acme Corp'))
    web.post(location, data={'project': ['0']})
    assert names(web) == ['Acme Corp', 'Acme Corp (imported)']


def test_nothing_selected_goes_back_to_the_preview(web):
    location = stage(web, project('Acme'))
    response = web.post(location, data={})
    assert response.status_code == 302 and response.headers['Location'].endswith(location)
    assert names(web) == []


def test_batches_then_the_rest_and_the_file_is_deleted(web, app):
    total = 2 * BATCH + 5
    location = stage(web, *[project(f'P{n:02d}') for n in range(total)])
    every = [str(n) for n in range(total)]
    first = web.post(location, data={'project': every}).get_data(as_text=True)
    assert len(names(web)) == BATCH == 10
    assert f'{BATCH + 5} more selected projects are waiting' in first and f'Import the next {BATCH}' in first
    assert len(staged_files(app)) == 2                                       # the file and its progress record
    second = web.post(location, data={'project': every}).get_data(as_text=True)
    assert len(names(web)) == 2 * BATCH and '5 more selected projects are waiting' in second
    third = web.post(location, data={'project': every}).get_data(as_text=True)
    assert len(names(web)) == total and '5 of 5 projects created' in third and 'waiting' not in third
    assert staged_files(app) == []
    assert web.get(location).status_code == 404


def test_already_imported_projects_are_not_imported_twice(web):
    location = stage(web, project('Acme'), project('Globex'))
    web.post(location, data={'project': ['0']})
    web.post(location, data={'project': ['0', '1']})
    assert names(web) == ['Acme', 'Globex']


def test_problem_projects_cannot_be_forced_in(web):
    location = stage(web, project(name=''))
    web.post(location, data={'project': ['0']})
    assert names(web) == []


@pytest.mark.parametrize('token', ['0' * 32, 'ABCDEF' * 5 + 'AB', '../etc', 'x'])
def test_unknown_and_malformed_tokens_are_404(web, token):
    assert web.get(f'/import/{token}').status_code == 404
    assert web.post(f'/import/{token}', data={'project': ['0']}).status_code == 404


def test_an_expired_token_is_404(web, app):
    import os
    import time
    location = stage(web, project('Acme'))
    for path in (app.config['CHARTER'].data_dir / '.imports').iterdir():
        os.utime(path, (time.time() - 25 * 3600,) * 2)
    assert web.get(location).status_code == 404


def test_a_failing_project_is_reported_and_the_rest_import(make):
    app = make(FailingImport(fail_on={2}))
    web = app.test_client()
    location = stage(web, project('One'), project('Two'), project('Three'))
    page = web.post(location, data={'project': ['0', '1', '2']}).get_data(as_text=True)
    assert 'task tracker' in page and names(web) == ['One', 'Three']
    preview = web.get(location).get_data(as_text=True)
    assert re.search(r'value="1"[^>]*checked', preview)                      # the failed one can be tried again


def test_text_from_the_file_is_escaped_on_every_page(web):
    evil = '<script>alert(1)</script>'
    notes = [dict(title=evil, content=evil, createdAt='2026-11-02T15:00:00Z')]
    location = stage(web, project(evil, tags=[evil], notes=notes, iscOpportunityLink=evil))
    for page in (web.get(location).get_data(as_text=True),
                 web.post(location, data={'project': ['0']}).get_data(as_text=True)):
        assert '<script>alert' not in page and '&lt;script&gt;' in page


def test_cross_origin_posts_are_refused_and_stage_nothing(web, app):
    response = web.post('/import', data={'file': (io.BytesIO(bundle(project())), 'x.json')},
                        content_type='multipart/form-data', headers={'Origin': 'https://evil.example'})
    assert response.status_code == 403 and staged_files(app) == []
    location = stage(web, project('Acme'))
    assert web.post(location, data={'project': ['0']}, headers={'Origin': 'https://evil.example'}).status_code == 403
    assert names(web) == []


def test_opening_the_import_page_sweeps_old_uploads(web, app):
    import os
    import time
    stage(web, project('Acme'))
    for path in (app.config['CHARTER'].data_dir / '.imports').iterdir():
        os.utime(path, (time.time() - 25 * 3600,) * 2)
    web.get('/import')
    assert staged_files(app) == []
