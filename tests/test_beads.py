import threading
import time

import pytest
from fakes import FakeTracker

from app import Settings, create_app
from beads import IssueSnapshots, IssueSyncer
from errors import TrackerUnavailable


@pytest.fixture
def project(tmp_path):
    (tmp_path / 'p').mkdir()
    return tmp_path / 'p'


@pytest.fixture
def syncer(project):
    tracker = FakeTracker()
    s = IssueSyncer(tracker, IssueSnapshots(), lambda: [project], interval=0.05)
    yield s
    s.stop()


def test_sync_saves_snapshot(syncer, project):
    syncer.tracker.issues = [dict(id='task-1')]
    syncer.sync(project, time.time())
    snap = syncer.snapshots.read(project)
    assert snap['items'] == [dict(id='task-1')] and snap['synced'] and not snap['failed']


def test_fresh_snapshot_is_not_resynced(syncer, project):
    syncer.sync(project, time.time())
    syncer.sync(project, time.time() - 60)
    assert syncer.tracker.calls == ['list_all']


def test_failure_keeps_last_items_and_flags(syncer, project):
    syncer.tracker.issues = [dict(id='task-1')]
    syncer.sync(project, time.time())
    syncer.tracker.fail = True
    syncer.sync(project, time.time() + 1)
    snap = syncer.snapshots.read(project)
    assert snap['failed'] is True and snap['items'] == [dict(id='task-1')]


def test_change_merges_into_synced_snapshot_without_listing(syncer, project):
    syncer.sync(project, time.time())
    syncer.tracker.calls.clear()
    syncer.change(project, lambda: syncer.tracker.create(project, 'A', '1'))
    assert syncer.tracker.calls == ['create']
    assert [i['title'] for i in syncer.snapshots.read(project)['items']] == ['A']


def test_change_before_first_sync_falls_back_to_listing(syncer, project):
    syncer.change(project, lambda: syncer.tracker.create(project, 'A', '1'))
    assert syncer.tracker.calls == ['create', 'list_all']
    assert syncer.snapshots.read(project)['synced']


def test_change_failure_propagates_and_leaves_snapshot(syncer, project):
    syncer.tracker.fail = True
    with pytest.raises(TrackerUnavailable):
        syncer.change(project, lambda: syncer.tracker.create(project, 'A', '1'))
    assert syncer.snapshots.read(project)['synced'] is None


def test_thread_syncs_stale_projects_and_stops(syncer, project):
    syncer.start()
    syncer.start()                                    # idempotent
    assert sum(t.name == 'charter-issue-sync' for t in threading.enumerate()) == 1
    deadline = time.time() + 5
    while not syncer.snapshots.read(project)['synced'] and time.time() < deadline:
        time.sleep(0.02)
    assert syncer.snapshots.read(project)['synced']
    syncer.stop()
    assert not any(t.name == 'charter-issue-sync' for t in threading.enumerate())


@pytest.fixture
def web(tmp_path):
    tracker = FakeTracker()
    app = create_app(Settings(tmp_path, background_sync=False), tracker=tracker)
    app.testing = True
    return app.test_client(), tracker


def test_create_app_uses_injected_tracker_end_to_end(web):
    client, tracker = web
    pid = client.post('/new', data={'name': 'Acme'}).location.rsplit('/', 1)[-1]
    assert tracker.calls == ['init']
    data = {'project': pid, 'title': 'Schedule review', 'priority': '1'}
    assert client.post('/issues/new', data=data).status_code == 302
    assert b'Schedule review' in client.get('/issues').data
    assert b'Schedule review' in client.get(f'/p/{pid}?tab=tasks').data
    task_id = tracker.issues[0]['id']
    assert client.post(f'/p/{pid}/tasks', data={'close': task_id}).status_code == 302
    assert tracker.issues[0]['status'] == 'closed'


def test_get_pages_never_call_the_tracker(web):
    client, tracker = web
    pid = client.post('/new', data={'name': 'Acme'}).location.rsplit('/', 1)[-1]
    tracker.calls.clear()
    for url in ('/issues', f'/p/{pid}?tab=tasks', f'/p/{pid}', '/'):
        assert client.get(url).status_code == 200
    assert tracker.calls == []


def test_sync_endpoint_refreshes_from_tracker(web):
    client, tracker = web
    pid = client.post('/new', data={'name': 'Acme'}).location.rsplit('/', 1)[-1]
    tracker.issues = [dict(id='task-9', title='Added elsewhere', priority=2, status='open', created_at='2026-01-01')]
    assert b'Added elsewhere' not in client.get('/issues').data
    client.post('/issues/sync', data={'project': pid})
    assert b'Added elsewhere' in client.get('/issues').data


def test_background_sync_starts_with_app_and_not_from_get(tmp_path):
    def sync_threads():
        return sum(t.name == 'charter-issue-sync' for t in threading.enumerate())
    before = sync_threads()
    quiet = create_app(Settings(tmp_path, background_sync=False), tracker=FakeTracker())
    quiet.test_client().get('/issues')
    assert sync_threads() == before                  # a GET no longer starts the worker
    loud = create_app(Settings(tmp_path, background_sync=True), tracker=FakeTracker())
    try:
        assert sync_threads() == before + 1
    finally:
        loud.extensions['charter'].syncer.stop()


def test_stop_is_reversible_and_manual_sync_still_works(syncer, project):
    syncer.start()
    syncer.stop()
    syncer.sync_all([project], time.time())            # the pool survives stop()
    assert syncer.snapshots.read(project)['synced']
    syncer.start()                                     # and the thread can be restarted
    assert sum(t.name == 'charter-issue-sync' for t in threading.enumerate()) == 1


def test_background_sync_is_opt_in(tmp_path, monkeypatch):
    assert Settings(tmp_path).background_sync is False
    monkeypatch.setenv('CHARTER_DATA', str(tmp_path))
    assert Settings.from_env().background_sync is False
    assert Settings.from_env(background_sync=True).background_sync is True


# ---- due dates on the bd command line --------------------------------------------------------------------------

class _Ran:
    returncode, stdout, stderr = 0, '{"id": "task-1"}', ''


@pytest.fixture
def ran(monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return _Ran()
    monkeypatch.setattr('beads.subprocess.run', fake_run)
    return calls


def test_create_passes_a_due_date_only_when_there_is_one(ran, tmp_path):
    from beads import BeadsCLI
    cli = BeadsCLI()
    cli.create(tmp_path, 'Plain', '2')
    cli.create(tmp_path, 'Dated', '1', '2026-12-20')
    assert not any(a.startswith('--due') for a in ran[0])
    assert '--due=2026-12-20' in ran[1] and '--title=Dated' in ran[1] and ran[1][-1] == '--json'


def test_set_due_sets_and_clears(ran, tmp_path):
    from beads import BeadsCLI
    cli = BeadsCLI()
    cli.set_due(tmp_path, 'task-1', '2026-12-20')
    cli.set_due(tmp_path, 'task-1', None)
    assert ran[0][1:] == ['update', 'task-1', '--due', '2026-12-20', '--json']
    assert ran[1][1:] == ['update', 'task-1', '--due', '', '--json']
