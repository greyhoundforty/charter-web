import json
import re

import pytest
from fakes import FakeTracker

import meetings
from app import Settings, create_app


def item(**over):
    return {**dict(id='m1', series='S1', title='Acme Corp: design review', start='2026-12-14T14:00:00',
                   end='2026-12-14T15:00:00', location='Teams', attendees=['A <a@example.com>'], body='Agenda'),
            **over}


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / 'od'
    path.mkdir()
    return path


def put(folder, *items, name='meetings-2026-12-14.json'):
    (folder / name).write_text(json.dumps(dict(version=1, meetings=list(items))))


@pytest.fixture
def make(tmp_path, folder):
    def build(*items):
        put(folder, *items)
        app = create_app(Settings(tmp_path / 'data', meetings_dir=folder), FakeTracker())
        app.testing = True
        return app
    return build


def new_project(client, name='Acme Corp'):
    response = client.post('/new', data={'name': name, 'tags': ''})
    assert response.status_code == 302
    return response.headers['Location'].rsplit('/', 1)[-1]


def key_of(app, ident='m1'):
    return meetings.meeting_key(ident)


def test_inbox_lists_unassigned_meeting_with_suggestion(make):
    app = make(item())
    client = app.test_client()
    pid = new_project(client)
    page = client.get('/meetings').get_data(as_text=True)
    assert 'Acme Corp: design review' in page and 'Confirm: Acme Corp' in page and f'value="{pid}"' in page


def test_confirm_assigns_and_removes_from_inbox(make):
    app = make(item())
    client = app.test_client()
    pid = new_project(client)
    key = key_of(app)
    assert client.post(f'/meetings/{key}/assign', data={'project': pid}).status_code == 302
    assert 'design review' not in client.get('/meetings').get_data(as_text=True)
    assert app.extensions['charter'].meetings.all()[key]['project'] == pid


def test_assign_to_unknown_project_is_rejected(make):
    app = make(item())
    client = app.test_client()
    assert client.post(f'/meetings/{key_of(app)}/assign', data={'project': 'nope'}).status_code == 404
    assert client.post(f'/meetings/{key_of(app)}/assign', data={'project': ''}).status_code == 400


def test_dismiss_hides_meeting(make):
    app = make(item())
    client = app.test_client()
    client.post(f'/meetings/{key_of(app)}/dismiss')
    assert 'design review' not in client.get('/meetings').get_data(as_text=True)


def test_inbox_escapes_script_in_title(make):
    app = make(item(title='<script>alert(1)</script>', attendees=['<img src=x onerror=1>']))
    page = app.test_client().get('/meetings').get_data(as_text=True)
    assert '<script>alert' not in page and '&lt;script&gt;' in page and '<img src=x' not in page


def test_inbox_says_folder_missing(tmp_path):
    app = create_app(Settings(tmp_path / 'data', meetings_dir=tmp_path / 'never'))
    page = app.test_client().get('/meetings').get_data(as_text=True)
    assert 'meetings folder is not available' in page


def test_feature_hidden_when_off(tmp_path):
    client = create_app(Settings(tmp_path)).test_client()
    assert client.get('/meetings').status_code == 404
    assert client.post(f'/meetings/{"0" * 32}/dismiss').status_code == 404
    assert '/meetings' not in client.get('/').get_data(as_text=True)


def test_nav_links_inbox_when_on(make):
    assert re.search(r'href="/meetings"', make().test_client().get('/').get_data(as_text=True))


def test_assign_requires_same_origin(make):
    app = make(item())
    client = app.test_client()
    pid = new_project(client)
    response = client.post(f'/meetings/{key_of(app)}/assign', data={'project': pid},
                           headers={'Origin': 'https://evil.example'})
    assert response.status_code == 403
    assert app.extensions['charter'].meetings.all()[key_of(app)]['project'] == ''
