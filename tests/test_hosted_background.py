import os
import time

import pytest
from fakes import FakeOIDC, FakeTracker
from test_hosted_web import LEE, SAM, Browser, hosted_settings

import app as app_module
import workspaces
from app import Settings, create_app
from web.common import all_project_paths

A, B = workspaces.user_id('sub-sam'), workspaces.user_id('sub-lee')


def make_project(folder, name, tracker=False):
    project = folder / name
    project.mkdir(parents=True)
    (project / 'project.json').write_text('{"name": "%s", "created": "2026-01-01", "tags": []}' % name)
    if tracker:
        (project / 'tasks' / '.beads').mkdir(parents=True)
    return project


@pytest.fixture
def data(tmp_path):
    return tmp_path / 'data'


def test_syncer_provider_covers_every_workspace(data):
    one = make_project(data / 'users' / A, 'one')
    two = make_project(data / 'users' / B, 'two')
    make_project(data / 'users' / B, 'three')
    app = create_app(hosted_settings(data), FakeTracker(), oidc=FakeOIDC())
    found = app.extensions['charter'].syncer.projects()
    assert one in found and two in found and len(found) == 3


def test_a_person_who_signs_in_later_is_covered_without_a_restart(data):
    app = create_app(hosted_settings(data), FakeTracker(), oidc=FakeOIDC(SAM))
    assert app.extensions['charter'].syncer.projects() == []
    web = Browser(app)
    web.get('/login', follow_redirects=True)
    web.post('/new', data={'name': 'Acme'})
    assert len(app.extensions['charter'].syncer.projects()) == 1


def test_not_hosted_covers_only_the_data_folder(data):
    mine = make_project(data, 'mine')
    make_project(data / 'users' / A, 'theirs')
    assert all_project_paths(data, hosted=False) == [mine]
    app = create_app(Settings(data), FakeTracker())
    assert app.extensions['charter'].syncer.projects() == [mine]


def test_all_project_paths_hosted_ignores_the_data_folders_own_projects(data):
    make_project(data, 'old-single-user-project')
    theirs = make_project(data / 'users' / A, 'theirs')
    assert all_project_paths(data, hosted=True) == [theirs]


def test_startup_sweeps_leftover_deletions_and_onboarding_folders_in_every_workspace(data):
    ago = time.time() - 2 * 3600
    for uid in (A, B):
        folder = data / 'users' / uid
        (folder / '.deleting-gone-1234abcd' / 'notes').mkdir(parents=True)
        (folder / '.onboard-old').mkdir()
        os.utime(folder / '.onboard-old', (ago, ago))
        (folder / '.onboard-fresh').mkdir()
    create_app(hosted_settings(data), FakeTracker(), oidc=FakeOIDC())
    for uid in (A, B):
        folder = data / 'users' / uid
        assert not (folder / '.deleting-gone-1234abcd').exists() and not (folder / '.onboard-old').exists()
        assert (folder / '.onboard-fresh').exists()


def test_configure_trackers_visits_every_workspace(data, monkeypatch):
    one = make_project(data / 'users' / A, 'one', tracker=True)
    two = make_project(data / 'users' / B, 'two', tracker=True)
    make_project(data / 'users' / B, 'no-tracker')
    seen = []
    monkeypatch.setattr(app_module, 'configure_tracker', seen.append)
    app = create_app(hosted_settings(data), FakeTracker(), oidc=FakeOIDC())
    result = app.test_cli_runner().invoke(args=['configure-trackers'])
    assert result.exit_code == 0 and sorted(seen) == sorted([one / 'tasks', two / 'tasks'])


def test_configure_trackers_single_user_is_unchanged(data, monkeypatch):
    mine = make_project(data, 'mine', tracker=True)
    seen = []
    monkeypatch.setattr(app_module, 'configure_tracker', seen.append)
    app = create_app(Settings(data), FakeTracker())
    app.test_cli_runner().invoke(args=['configure-trackers'])
    assert seen == [mine / 'tasks']


class Recording(FakeTracker):
    def __init__(self):
        super().__init__()
        self.listed = []

    def list_all(self, project):
        self.listed.append(project)
        return super().list_all(project)


def test_one_persons_sync_now_does_not_touch_anothers(data):
    tracker = Recording()
    oidc = FakeOIDC(SAM)
    app = create_app(hosted_settings(data), tracker, oidc=oidc)
    app.testing = True
    sam, lee = Browser(app), Browser(app)
    sam.get('/login', follow_redirects=True)
    oidc.claims = LEE
    lee.get('/login', follow_redirects=True)
    sam.post('/new', data={'name': 'Sams'})
    lee.post('/new', data={'name': 'Lees'})
    tracker.listed.clear()
    assert sam.post('/tasks/sync', data={}).status_code == 302
    assert [p.parent.name for p in tracker.listed] == [A]
    tracker.listed.clear()
    assert lee.post('/tasks/sync', data={}).status_code == 302
    assert [p.parent.name for p in tracker.listed] == [B]
