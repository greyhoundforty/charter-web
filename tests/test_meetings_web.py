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
    page = client.get('/meetings').get_data(as_text=True)
    assert 'Assign' not in page and 'Restore' in page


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


def place(app, client, **over):
    pid = new_project(client)
    key = key_of(app, over.get('id', 'm1'))
    client.post(f'/meetings/{key}/assign', data={'project': pid})
    return pid, key


def tab(client, pid, day='2026-12-14'):
    return client.get(f'/p/{pid}?tab=engagements&month=2026-12&day={day}').get_data(as_text=True)


def test_assigned_meeting_appears_on_its_day(make):
    app = make(item())
    client = app.test_client()
    pid, _ = place(app, client)
    assert 'chip meeting' in tab(client, pid, day='2026-12-01')
    page = tab(client, pid)
    assert 'Make task' in page and 'Add note' in page and 'design review' in page
    assert 'Nothing on this day yet' not in page
    assert 'Make task' not in tab(client, pid, day='2026-12-15')


def test_make_task_creates_task_due_on_meeting_day(make):
    app = make(item())
    client = app.test_client()
    pid, key = place(app, client)
    tracker = app.extensions['charter'].tracker
    response = client.post(f'/p/{pid}/meetings/{key}/task')
    assert response.status_code == 302 and 'day=2026-12-14' in response.headers['Location']
    assert [(i['title'], i['due_at'][:10]) for i in tracker.issues] == [('Acme Corp: design review', '2026-12-14')]
    assert app.extensions['charter'].meetings.all()[key]['task'] == 'task-1'
    assert 'Task created' in tab(client, pid)


def test_make_task_twice_creates_one_task(make):
    app = make(item())
    client = app.test_client()
    pid, key = place(app, client)
    client.post(f'/p/{pid}/meetings/{key}/task')
    client.post(f'/p/{pid}/meetings/{key}/task')
    assert len(app.extensions['charter'].tracker.issues) == 1


def test_add_note_creates_prefilled_note(make):
    app = make(item())
    client = app.test_client()
    pid, key = place(app, client)
    client.post(f'/p/{pid}/meetings/{key}/note')
    client.post(f'/p/{pid}/meetings/{key}/note')
    notes = app.extensions['charter'].notes.list(app.config['CHARTER'].data_dir / pid)
    assert len(notes) == 1
    assert notes[0]['title'] == 'Acme Corp: design review (2026-12-14)'
    assert 'a@example.com' in notes[0]['body'] and 'Agenda' in notes[0]['body'] and '14:00–15:00' in notes[0]['body']
    assert 'Note added' in tab(client, pid)


def test_actions_refuse_meeting_of_another_project(make):
    app = make(item())
    client = app.test_client()
    pid, key = place(app, client)
    other = new_project(client, 'Other Co')
    assert client.post(f'/p/{other}/meetings/{key}/task').status_code == 404
    assert client.post(f'/p/{other}/meetings/{key}/note').status_code == 404
    assert client.post(f'/p/{pid}/meetings/{"0" * 32}/task').status_code == 404
    assert app.extensions['charter'].tracker.issues == []


def test_meeting_of_deleted_project_returns_to_inbox(make):
    app = make(item())
    client = app.test_client()
    pid, _ = place(app, client)
    assert client.post(f'/p/{pid}/delete').status_code == 302
    assert 'design review' in client.get('/meetings').get_data(as_text=True)


def test_long_agenda_does_not_break_tab(make):
    app = make(item(body='x' * 99999, attendees=[f'person{i}@example.com' for i in range(500)], title='T' * 999))
    client = app.test_client()
    pid, key = place(app, client)
    assert client.get(f'/p/{pid}?tab=engagements&month=2026-12&day=2026-12-14').status_code == 200
    client.post(f'/p/{pid}/meetings/{key}/note')
    assert client.get(f'/p/{pid}').status_code == 200


def test_tab_works_with_feature_off(tmp_path):
    client = create_app(Settings(tmp_path), FakeTracker()).test_client()
    pid = new_project(client)
    assert client.get(f'/p/{pid}?tab=engagements').status_code == 200


def test_double_press_makes_one_task_and_one_note(make):
    import threading
    import time
    app = make(item())
    client = app.test_client()
    pid, key = place(app, client)
    tracker = app.extensions['charter'].tracker
    original = tracker.create

    def slow(*args, **kwargs):
        time.sleep(0.3)
        return original(*args, **kwargs)

    tracker.create = slow
    results = []
    threads = [threading.Thread(target=lambda url=url: results.append(
        app.test_client().post(url).status_code)) for url in [f'/p/{pid}/meetings/{key}/task'] * 2
        + [f'/p/{pid}/meetings/{key}/note'] * 2]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(tracker.issues) == 1
    assert len(app.extensions['charter'].notes.list(app.config['CHARTER'].data_dir / pid)) == 1


def test_long_title_still_gets_a_note(make):
    app = make(item(title='T' * 500))
    client = app.test_client()
    pid, key = place(app, client)
    assert client.post(f'/p/{pid}/meetings/{key}/note').status_code == 302


def test_unassign_from_calendar_returns_meeting_to_inbox(make):
    app = make(item())
    client = app.test_client()
    pid, key = place(app, client)
    assert 'Unassign' in tab(client, pid)
    assert client.post(f'/p/{pid}/meetings/{key}/unassign').status_code == 302
    assert 'design review' in client.get('/meetings').get_data(as_text=True)
    assert client.post(f'/p/{pid}/meetings/{key}/unassign').status_code == 404


def test_dismissed_meetings_can_be_restored(make):
    app = make(item())
    client = app.test_client()
    key = key_of(app)
    client.post(f'/meetings/{key}/dismiss')
    page = client.get('/meetings').get_data(as_text=True)
    assert 'Restore' in page
    client.post(f'/meetings/{key}/restore')
    assert 'Confirm' in client.get('/meetings').get_data(as_text=True) or 'Choose a project' in client.get(
        '/meetings').get_data(as_text=True)
    assert 'Restore' not in client.get('/meetings').get_data(as_text=True)


def test_enter_key_in_the_form_prefers_the_picked_project(make):
    app = make(item())
    client = app.test_client()
    suggested = new_project(client, 'Acme Corp')
    picked = new_project(client, 'Other Co')
    key = key_of(app)
    client.post(f'/meetings/{key}/assign', data={'project': [suggested, picked]})     # button, then dropdown
    assert app.extensions['charter'].meetings.all()[key]['project'] == picked
    app.extensions['charter'].meetings.unassign(key)
    client.post(f'/meetings/{key}/assign', data={'project': [suggested, '']})         # Confirm clicked
    assert app.extensions['charter'].meetings.all()[key]['project'] == suggested


def test_dismiss_all_button(make):
    app = make(item(id='a'), item(id='b', title='Other'))
    client = app.test_client()
    assert 'Dismiss all' in client.get('/meetings').get_data(as_text=True)
    assert client.post('/meetings/dismiss-all').status_code == 302
    assert 'Assign' not in client.get('/meetings').get_data(as_text=True)


def test_day_panel_links_to_the_note_and_more_counts_meetings(make):
    items = [item(id=f'm{i}', title=f'Meeting {i}', start=f'2026-12-14T0{i}:00:00') for i in range(1, 6)]
    app = make(*items)
    client = app.test_client()
    pid = new_project(client)
    for i in range(1, 6):
        client.post(f'/meetings/{key_of(app, f"m{i}")}/assign', data={'project': pid})
    client.post(f'/p/{pid}/meetings/{key_of(app, "m1")}/note')
    page = tab(client, pid)
    nid = app.extensions['charter'].meetings.all()[key_of(app, 'm1')]['note']
    assert f'href="/p/{pid}/note/{nid}"' in page
    assert '+3 more' in page                                            # five meetings, two shown in the cell


def test_create_project_from_a_meeting(make):
    app = make(item(title='Newco: kickoff', series='S9'), item(id='m2', series='S9', title='Weekly sync'))
    client = app.test_client()
    key = key_of(app)
    page = client.get('/meetings').get_data(as_text=True)
    assert 'value="Newco"' in page and 'Create and assign' in page            # a guessed name to edit
    response = client.post(f'/meetings/{key}/create-project', data={'name': 'Newco Inc'})
    assert response.status_code == 302 and response.headers['Location'].endswith('/meetings')
    store = app.extensions['charter'].meetings
    pid = store.all()[key]['project']
    assert pid.startswith('newco-inc-') and 'Newco Inc' in client.get('/').get_data(as_text=True)
    assert client.get(f'/p/{pid}').status_code == 200
    page = client.get('/meetings').get_data(as_text=True)                      # the same series is suggested next
    assert 'Confirm: Newco Inc' in page and 'Weekly sync' in page


def test_create_project_from_a_meeting_needs_a_name_and_a_known_meeting(make):
    app = make(item())
    client = app.test_client()
    key = key_of(app)
    assert client.post(f'/meetings/{key}/create-project', data={'name': '  '}).status_code == 400
    assert client.post(f'/meetings/{key}/create-project', data={'name': 'x' * 121}).status_code == 400
    assert client.post(f'/meetings/{"0" * 32}/create-project', data={'name': 'Newco'}).status_code == 404
    assert app.extensions['charter'].meetings.all()[key]['project'] == ''
    assert not [p for p in app.config['CHARTER'].data_dir.iterdir() if not p.name.startswith('.')]


def test_create_project_from_a_meeting_is_off_without_the_feature(tmp_path):
    client = create_app(Settings(tmp_path), FakeTracker()).test_client()
    assert client.post(f'/meetings/{"0" * 32}/create-project', data={'name': 'Newco'}).status_code == 404


def test_new_project_form_still_works(make):
    client = make().test_client()
    assert client.post('/new', data={'name': 'Plain Project', 'tags': ''}).status_code == 302
    assert 'Plain Project' in client.get('/').get_data(as_text=True)


def test_pressing_create_twice_makes_one_project(make):
    app = make(item())
    client = app.test_client()
    key = key_of(app)
    data_dir = app.config['CHARTER'].data_dir

    def projects():
        return [p for p in data_dir.iterdir() if not p.name.startswith('.')]

    client.post(f'/meetings/{key}/create-project', data={'name': 'Newco'})
    client.post(f'/meetings/{key}/create-project', data={'name': 'Newco'})
    assert len(projects()) == 1


def test_stale_tab_does_not_move_a_placed_meeting(make):
    app = make(item())
    client = app.test_client()
    pid, key = place(app, client)
    client.post(f'/p/{pid}/meetings/{key}/note')
    before = app.extensions['charter'].meetings.all()[key]
    client.post(f'/meetings/{key}/create-project', data={'name': 'Other'})
    after = app.extensions['charter'].meetings.all()[key]
    assert (after['project'], after['note']) == (pid, before['note']) and before['note']
    assert len([p for p in app.config['CHARTER'].data_dir.iterdir() if not p.name.startswith('.')]) == 1


def test_meeting_of_a_deleted_project_can_get_a_new_project(make):
    app = make(item())
    client = app.test_client()
    pid, key = place(app, client)
    client.post(f'/p/{pid}/delete')
    client.post(f'/meetings/{key}/create-project', data={'name': 'Newco'})
    assert app.extensions['charter'].meetings.all()[key]['project'].startswith('newco-')


def test_failed_assign_removes_the_new_project(make, monkeypatch):
    app = make(item())
    client = app.test_client()
    store = app.extensions['charter'].meetings
    monkeypatch.setattr(store, 'assign', lambda *a, **k: (_ for _ in ()).throw(OSError('disk')))
    with pytest.raises(OSError):
        client.post(f'/meetings/{key_of(app)}/create-project', data={'name': 'Newco'})
    assert not [p for p in app.config['CHARTER'].data_dir.iterdir() if not p.name.startswith('.')]


def test_failed_project_creation_does_not_save_new_tags(make):
    app = make()
    client = app.test_client()
    bad = client.post('/new', data={'name': 'X', 'new_tag': 'brandnew', 'IBM Sales Cloud': 'javascript:x'})
    assert bad.status_code == 400 and 'brandnew' not in client.get('/tags').get_data(as_text=True)
    app.extensions['charter'].tracker.fail = True
    assert client.post('/new', data={'name': 'X', 'new_tag': 'brandnew'}).status_code == 503
    assert 'brandnew' not in client.get('/tags').get_data(as_text=True)
    app.extensions['charter'].tracker.fail = False
    assert client.post('/new', data={'name': 'X', 'new_tag': 'brandnew'}).status_code == 302
    assert 'brandnew' in client.get('/tags').get_data(as_text=True)
