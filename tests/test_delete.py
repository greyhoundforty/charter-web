import json
import os
import threading
import time

import pytest
from fakes import FakeTracker

import workspace
from app import Settings, create_app
from beads import IssueSnapshots, IssueSyncer
from chats import ChatRepo
from errors import Conflict, NotFound, StorageError
from web.common import project_paths

CID = 'a' * 32


def make_project(data_dir, name, **files):
    path = data_dir / name
    for folder in ('docs', 'notes', 'tasks', 'conversations'):
        (path / folder).mkdir(parents=True)
    (path / 'project.json').write_text(json.dumps({'name': name, 'created': '2026-01-01T00:00:00Z'}))
    (path / 'links.json').write_text('{}')
    for relative, content in files.items():
        (path / relative).write_text(content)
    return path


@pytest.fixture
def data(tmp_path):
    return tmp_path


def leftovers(data_dir):
    return [p.name for p in data_dir.iterdir() if p.name.startswith('.deleting-')]


# ---- workspace.delete_project -------------------------------------------------------------------

def test_delete_removes_only_that_project(data):
    keep = make_project(data, 'keep', **{'notes/n.md': 'x'})
    gone = make_project(data, 'gone', **{'notes/n.md': 'x', 'docs/d.txt': 'y'})
    (data / 'tags.json').write_text('{"powervs": "https://example.org"}')
    workspace.delete_project(gone, ChatRepo())
    assert not gone.exists() and leftovers(data) == []
    assert (keep / 'notes/n.md').read_text() == 'x'
    assert (data / 'tags.json').read_text() == '{"powervs": "https://example.org"}'
    assert [p.name for p in project_paths(data)] == ['keep']


def test_symlinks_inside_a_project_are_never_followed(data, tmp_path_factory):
    outside = tmp_path_factory.mktemp('outside')
    (outside / 'precious.txt').write_text('keep me')
    (outside / 'folder').mkdir()
    (outside / 'folder' / 'inner.txt').write_text('keep me too')
    project = make_project(data, 'p')
    (project / 'docs' / 'link-to-file').symlink_to(outside / 'precious.txt')
    (project / 'notes' / 'link-to-dir').symlink_to(outside / 'folder')
    (project / 'tasks').rmdir()
    (project / 'tasks').symlink_to(outside / 'folder')       # a whole top-level folder that is a link
    workspace.delete_project(project, ChatRepo())
    assert not project.exists()
    assert (outside / 'precious.txt').read_text() == 'keep me'
    assert (outside / 'folder' / 'inner.txt').read_text() == 'keep me too'


def test_refuses_while_a_conversation_is_being_answered(data):
    project = make_project(data, 'p')
    repo = ChatRepo()
    held, release = threading.Event(), threading.Event()

    def hold():
        with repo.exclusive(project, CID):
            held.set()
            release.wait(5)
    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert held.wait(5)
        with pytest.raises(Conflict, match='Bob is answering'), repo.quiesced(project):
            pass
        with pytest.raises(Conflict, match='Bob is answering'):
            workspace.delete_project(project, repo)
        assert (project / 'project.json').exists() and leftovers(data) == []
    finally:
        release.set()
        thread.join(5)
    with repo.quiesced(project):
        pass
    workspace.delete_project(project, repo)
    assert not project.exists()


def test_idle_lock_files_do_not_count_as_busy(data):
    project = make_project(data, 'p', **{f'conversations/.{CID}.lock': ''})
    with ChatRepo().quiesced(project), ChatRepo().quiesced(data / 'missing'):
        pass


def test_no_reply_can_start_while_the_project_is_being_removed(data):
    project = make_project(data, 'p', **{f'conversations/.{CID}.lock': ''})
    repo = ChatRepo()
    with repo.quiesced(project), pytest.raises(Conflict, match='is answering'), repo.exclusive(project, CID):
        pass


def test_a_transient_removal_failure_is_retried(data, monkeypatch):
    project = make_project(data, 'p')
    real, calls = workspace.shutil.rmtree, []

    def flaky(path):
        calls.append(path)
        if len(calls) == 1:
            raise OSError(66, 'Directory not empty')
        real(path)
    monkeypatch.setattr(workspace.shutil, 'rmtree', flaky)
    monkeypatch.setattr(workspace.time, 'sleep', lambda s: None)
    workspace.delete_project(project, ChatRepo())
    assert len(calls) == 2 and leftovers(data) == [] and not project.exists()


@pytest.mark.skipif(os.geteuid() == 0, reason='root ignores file permissions')
def test_a_real_partial_failure_leaves_a_swept_leftover(data):
    project = make_project(data, 'p', **{'docs/keep.txt': 'x'})
    locked = project / 'docs'
    locked.chmod(0o500)                                   # cannot unlink files inside
    try:
        with pytest.raises(StorageError, match=r'\.deleting-p-[0-9a-f]{8}'):
            workspace.delete_project(project, ChatRepo())
        left = [data / n for n in leftovers(data)]
        assert len(left) == 1 and project_paths(data) == []
        assert workspace.sweep_deleted(data) == 0         # still locked: tolerated, retried later
    finally:
        for folder in data.glob('.deleting-*/docs'):
            folder.chmod(0o700)
    assert workspace.sweep_deleted(data) == 1 and leftovers(data) == []


def test_sweep_removes_only_our_leftovers(data):
    (data / '.deleting-old-1234abcd' / 'docs').mkdir(parents=True)
    (data / '.deleting-old-1234abcd' / 'docs' / 'f.txt').write_text('x')
    (data / '.onboard-inprogress').mkdir()
    (data / '.hidden').mkdir()
    (data / 'tags.json').write_text('{}')
    keep = make_project(data, 'keep')
    assert workspace.sweep_deleted(data) == 1
    assert sorted(p.name for p in data.iterdir()) == ['.hidden', '.onboard-inprogress', 'keep', 'tags.json']
    assert (keep / 'project.json').exists()


def test_starting_the_app_finishes_interrupted_removals(data):
    (data / '.deleting-old-1234abcd').mkdir()
    create_app(Settings(data))
    assert leftovers(data) == []


def test_leftovers_are_invisible_to_listings_and_syncs(data):
    make_project(data, 'keep')
    ghost = make_project(data, 'ghost')
    ghost.rename(data / '.deleting-ghost-1234abcd')
    assert [p.name for p in project_paths(data)] == ['keep']
    app = create_app(Settings(data, background_sync=False), tracker=FakeTracker())
    client = app.test_client()
    home = client.get('/').get_data(as_text=True)
    assert 'keep' in home and 'ghost' not in home and client.get('/issues').status_code == 200
    assert client.post('/issues/sync').status_code == 302


def test_failed_removal_hides_the_project_and_says_where_the_leftover_is(data, monkeypatch):
    project = make_project(data, 'p')

    def boom(path):
        raise PermissionError(13, 'Permission denied')
    monkeypatch.setattr(workspace.shutil, 'rmtree', boom)
    with pytest.raises(StorageError, match=r'\.deleting-p-[0-9a-f]{8}.*Permission denied'):
        workspace.delete_project(project, ChatRepo())
    assert project_paths(data) == [] and len(leftovers(data)) == 1


def test_deleting_twice_is_not_found(data):
    project = make_project(data, 'p')
    workspace.delete_project(project, ChatRepo())
    with pytest.raises(NotFound):
        workspace.delete_project(project, ChatRepo())


def test_stats_count_what_would_be_removed(data):
    project = make_project(data, 'p', **{'notes/a.md': 'x', 'notes/b.md': 'x', 'docs/d.txt': 'y', 'docs/.hidden': 'z',
                                         f'conversations/{CID}.json': '{}', 'conversations/junk.json': '{}'})
    snapshots = IssueSnapshots()
    snapshots.save(project, [dict(id='t1', status='open'), dict(id='t2', status='tombstone')])
    assert workspace.project_stats(project, snapshots) == dict(notes=2, documents=1, conversations=1, issues=1)


# ---- the syncer tolerates a project that disappears -----------------------------------------------

def test_sync_of_a_deleted_project_is_silent(data):
    project = make_project(data, 'p')
    workspace.delete_project(project, ChatRepo())
    syncer = IssueSyncer(FakeTracker(), IssueSnapshots(), lambda: [], interval=60)
    syncer.sync(project, time.time())               # no exception, nothing recreated
    assert not project.exists()
    syncer.stop()


def test_project_deleted_while_listing_is_silent(data):
    project = make_project(data, 'p')

    class Vanishing(FakeTracker):
        def list_all(self, project):
            workspace.shutil.rmtree(project)
            raise OSError('directory vanished')
    syncer = IssueSyncer(Vanishing(), IssueSnapshots(), lambda: [], interval=60)
    syncer.sync(project, time.time())
    assert not project.exists()


def test_a_real_sync_error_still_raises(data):
    project = make_project(data, 'p')

    class Broken(IssueSnapshots):
        def save(self, project, items):
            raise FileNotFoundError('not the project')
    syncer = IssueSyncer(FakeTracker(), Broken(), lambda: [], interval=60)
    with pytest.raises(FileNotFoundError):
        syncer.sync(project, time.time())


# ---- the web routes --------------------------------------------------------------------------------

@pytest.fixture
def web(data):
    app = create_app(Settings(data, background_sync=False), tracker=FakeTracker())
    app.testing = True
    return app.test_client()


@pytest.fixture
def two_projects(web):
    ids = [web.post('/new', data={'name': name}).location.rsplit('/', 1)[-1] for name in ('Doomed', 'Keeper')]
    return ids


def test_confirmation_page_shows_what_will_go_and_deletes_nothing(web, two_projects, data):
    doomed, _ = two_projects
    web.post(f'/p/{doomed}/note', data={'title': 'T', 'body': 'b'})
    page = web.get(f'/p/{doomed}/delete').get_data(as_text=True)
    assert 'Delete “Doomed”?' in page and '1 note<' in page and '0 uploaded documents' in page
    assert 'cannot be undone' in page and 'Resource tags are shared' in page
    assert (data / doomed / 'project.json').exists()


def test_project_page_links_to_the_confirmation(web, two_projects):
    doomed, _ = two_projects
    assert f'/p/{doomed}/delete' in web.get(f'/p/{doomed}').get_data(as_text=True)


def test_post_deletes_and_leaves_other_projects_alone(web, two_projects, data):
    doomed, keeper = two_projects
    web.post('/tags', data={'tag': 'powervs'})
    response = web.post(f'/p/{doomed}/delete')
    assert response.status_code == 302 and response.location == '/'
    home = web.get('/').get_data(as_text=True)
    assert 'Doomed' not in home and 'Keeper' in home
    assert web.get(f'/p/{doomed}').status_code == 404
    assert web.get(f'/p/{doomed}/delete').status_code == 404
    assert web.post(f'/p/{doomed}/delete').status_code == 404
    assert web.get(f'/p/{keeper}').status_code == 200
    assert 'powervs' in (data / 'tags.json').read_text() and leftovers(data) == []


def test_foreign_origin_cannot_delete(web, two_projects, data):
    doomed, _ = two_projects
    response = web.post(f'/p/{doomed}/delete', headers={'Origin': 'https://evil.example'})
    assert response.status_code == 403 and (data / doomed / 'project.json').exists()


def test_bad_project_ids_are_not_found(web):
    for pid in ('nope', 'Bad_Slug'):
        assert web.get(f'/p/{pid}/delete').status_code == 404
        assert web.post(f'/p/{pid}/delete').status_code == 404


def test_busy_conversation_blocks_deletion_with_409(web, two_projects, data):
    doomed, _ = two_projects
    repo = web.application.extensions['charter'].chats.repo
    held, release = threading.Event(), threading.Event()

    def hold():
        with repo.exclusive(data / doomed, CID):
            held.set()
            release.wait(5)
    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert held.wait(5)
        response = web.post(f'/p/{doomed}/delete')
        assert response.status_code == 409 and b'Bob is answering' in response.data
        assert (data / doomed / 'project.json').exists()
    finally:
        release.set()
        thread.join(5)


def test_removal_failure_is_a_clear_500(web, two_projects, monkeypatch):
    doomed, _ = two_projects

    def boom(path):
        raise PermissionError(13, 'Permission denied')
    monkeypatch.setattr(workspace.shutil, 'rmtree', boom)
    response = web.post(f'/p/{doomed}/delete')
    assert response.status_code == 500 and b'could not be fully deleted' in response.data
    assert 'Doomed' not in web.get('/').get_data(as_text=True)


# ---- end to end with the real Beads CLI ---------------------------------------------------------------

@pytest.mark.integration
def test_deleting_a_project_with_a_real_beads_tracker(data):
    app = create_app(Settings(data, background_sync=False))
    app.testing = True
    client = app.test_client()
    pid = client.post('/new', data={'name': 'Real tracker'}).location.rsplit('/', 1)[-1]
    client.post(f'/p/{pid}/tasks', data={'title': 'A task'})
    client.post(f'/p/{pid}/note', data={'title': 'N', 'body': 'b'})
    assert (data / pid / 'tasks' / '.beads').is_dir()
    assert client.post(f'/p/{pid}/delete').status_code == 302
    assert not (data / pid).exists() and leftovers(data) == []
    assert client.get('/issues').status_code == 200


def test_a_symlinked_project_directory_is_refused(web, two_projects, data):
    doomed, keeper = two_projects
    (data / 'linked').symlink_to(data / doomed)
    assert web.get('/p/linked/delete').status_code == 404
    assert web.post('/p/linked/delete').status_code == 404
    assert (data / doomed / 'project.json').exists() and (data / keeper / 'project.json').exists()


# ---- Host allowlist (DNS rebinding) --------------------------------------------------------------------

@pytest.mark.parametrize('host', ['localhost', 'localhost:8080', '127.0.0.1:8080', '[::1]:8080', 'LOCALHOST:8080'])
def test_local_host_names_are_allowed(web, host):
    assert web.get('/', headers={'Host': host}).status_code == 200


FOREIGN_HOSTS = ['evil.example', 'evil.example:8080', 'localhost.evil.example', '127.0.0.1.evil.example',
                 '192.168.1.20:8080']


@pytest.mark.parametrize('host', FOREIGN_HOSTS)
def test_other_host_names_are_refused_for_every_request(web, host):
    response = web.get('/', headers={'Host': host})
    assert response.status_code == 403 and b'CHARTER_ALLOWED_HOSTS' in response.data
    assert web.get('/static/style.css', headers={'Host': host}).status_code == 403


def test_a_dns_rebinding_delete_is_blocked_even_with_a_matching_origin(web, two_projects, data):
    doomed, _ = two_projects
    headers = {'Host': 'evil.example:8080', 'Origin': 'http://evil.example:8080'}
    response = web.post(f'/p/{doomed}/delete', headers=headers)
    assert response.status_code == 403 and (data / doomed / 'project.json').exists()


def test_extra_hosts_can_be_allowed(data, monkeypatch):
    monkeypatch.setenv('CHARTER_DATA', str(data))
    monkeypatch.setenv('CHARTER_ALLOWED_HOSTS', ' Charter.Lan , other.example ')
    settings = Settings.from_env()
    assert settings.allowed_hosts == ('localhost', '127.0.0.1', '::1', 'charter.lan', 'other.example')
    client = create_app(settings, tracker=FakeTracker()).test_client()
    assert client.get('/', headers={'Host': 'charter.lan:8080'}).status_code == 200
    assert client.get('/', headers={'Host': 'evil.example'}).status_code == 403
    assert Settings.from_env(background_sync=True).allowed_hosts == settings.allowed_hosts
