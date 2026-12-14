import json
import os
import stat
import time

import pytest
from export_bundle import EXPORT_DATE, project
from fakes import FakeTracker

import importer
from app import Settings, create_app
from errors import NotFound, TrackerUnavailable
from ids import is_slug
from web.common import project_paths, root
from web.imports import existing_names, import_project


class FailingImport(FakeTracker):
    """Fails the Nth import, so a project breaks part way through."""

    def __init__(self, fail_on=()):
        super().__init__()
        self.fail_on, self.imports = set(fail_on), 0

    def import_issues(self, project, rows):
        self.imports += 1
        if self.imports in self.fail_on:
            raise TrackerUnavailable('The task tracker could not finish this operation. Please retry.')
        super().import_issues(project, rows)


@pytest.fixture
def make(tmp_path):
    def build(tracker=None):
        app = create_app(Settings(tmp_path / 'data'), tracker or FakeTracker())
        app.testing = True
        return app
    return build


def item(raw=None, index=0, **overrides):
    return importer.map_project(raw if raw is not None else project(**overrides), index, EXPORT_DATE)


# ---- staging ---------------------------------------------------------------------------------------------------

def test_stage_round_trip_and_delete(tmp_path):
    stage = importer.Stage(tmp_path)
    token = stage.save(b'{"a": 1}')
    assert len(token) == 32 and stage.load(token) == (b'{"a": 1}', [])
    stage.mark_done(token, [2, 0])
    stage.mark_done(token, [2, 5])
    assert stage.load(token) == (b'{"a": 1}', [0, 2, 5])
    stage.delete(token)
    with pytest.raises(NotFound):
        stage.load(token)
    stage.delete(token)                                                   # deleting twice is fine


@pytest.mark.parametrize('token', ['../x', '..', 'ABCDEF0123456789ABCDEF0123456789', 'abc', '', 'g' * 32, '0' * 31,
                                   '0' * 33, '0' * 32, 'a/b', None, 5])
def test_bad_tokens_are_not_found(tmp_path, token):
    stage = importer.Stage(tmp_path)
    with pytest.raises(NotFound):
        stage.load(token)
    stage.delete(token)                                                   # never raises, never touches other files
    with pytest.raises(NotFound):
        stage.mark_done(token, [1])


def test_expired_files_are_swept_and_not_readable(tmp_path):
    stage = importer.Stage(tmp_path)
    old, forgotten, fresh = stage.save(b'old'), stage.save(b'forgotten'), stage.save(b'fresh')
    stage.mark_done(forgotten, [1])
    long_ago = time.time() - 25 * 3600
    for path in stage.folder.iterdir():
        if path.name.startswith((old, forgotten)):
            os.utime(path, (long_ago, long_ago))
    with pytest.raises(NotFound):                        # an expired upload cannot be read, swept or not
        stage.load(old)
    assert stage.sweep() == 1                            # and the sweep removes the one nobody asked for
    assert sorted(p.name for p in stage.folder.iterdir()) == [f'{fresh}.json']
    assert stage.load(fresh)[0] == b'fresh'


def test_stage_files_are_private_and_hidden(tmp_path):
    stage = importer.Stage(tmp_path)
    token = stage.save(b'x')
    stage.mark_done(token, [1])
    assert stat.S_IMODE(stage.folder.stat().st_mode) == 0o700
    for path in stage.folder.iterdir():
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stage.folder.name.startswith('.')


def test_a_staged_folder_is_never_listed_as_a_project(make):
    app = make()
    with app.test_request_context('/'):
        importer.Stage(root()).save(b'x')
        assert project_paths(root()) == []


# ---- running an import -----------------------------------------------------------------------------------------

def test_import_creates_the_project_with_everything(make):
    app = make()
    with app.test_request_context('/'):
        result = import_project(item(), set())
        assert result.error is None and result.name == 'Acme Corp' and result.pid.startswith('acme-corp-')
        assert (result.notes, result.tasks) == (3, 5)        # two notes and the details note; 3 tasks and 2 meetings
        path = root() / result.pid
        meta = json.loads((path / 'project.json').read_text())
        assert meta['name'] == 'Acme Corp' and meta['tags'] == ['powervs', 'vpc']
        links = json.loads((path / 'links.json').read_text())
        assert links['IBM Sales Cloud'].startswith('https://isc.')
        assert links['OneDrive folder'].startswith('https://onedrive.')
        notes = {n['title']: n for n in app.extensions['charter'].notes.list(path)}
        assert set(notes) == {'Kickoff call', 'Imported note', 'Imported from Charter for macOS'}
        assert notes['Kickoff call']['created'] == '2026-11-02T15:00:00.000000+00:00'
        assert 'Stage:** Refine' in notes['Imported from Charter for macOS']['body']
        tracker = app.extensions['charter'].tracker
        assert len(tracker.issues) == 5
        snapshot = app.extensions['charter'].syncer.snapshots.read(path)
        assert len(snapshot['items']) == 5 and snapshot['synced']
        directory = json.loads((root() / 'tags.json').read_text())
        assert 'powervs' in directory and 'vpc' in directory


def test_a_project_with_nothing_but_a_name_imports(make):
    app = make()
    with app.test_request_context('/'):
        result = import_project(item(raw=dict(name='Bare')), set())
        assert result.error is None and (result.notes, result.tasks) == (0, 0)
        assert app.extensions['charter'].tracker.calls.count('import_issues') == 0      # nothing to import


def test_duplicate_names_are_renamed_in_order(make):
    app = make()
    with app.test_request_context('/'):
        existing = existing_names()
        first = import_project(item(), existing)
        second = import_project(item(index=1), existing)
        third = import_project(item(index=2), existing)
        fourth = import_project(item(index=3), existing)
        assert [r.name for r in (first, second, third, fourth)] == [
            'Acme Corp', 'Acme Corp (imported)', 'Acme Corp (imported 2)', 'Acme Corp (imported 3)']
        assert existing_names() == {'acme corp', 'acme corp (imported)', 'acme corp (imported 2)',
                                    'acme corp (imported 3)'}


def test_a_name_that_matches_an_existing_project_ignoring_case_is_renamed(make):
    app = make()
    with app.test_request_context('/'):
        import_project(item(name='ACME corp'), existing_names())
        assert import_project(item(name='Acme Corp'), existing_names()).name == 'Acme Corp (imported)'


def test_a_long_name_stays_within_the_limit_when_renamed(make):
    app = make()
    with app.test_request_context('/'):
        existing = existing_names()
        long = 'L' * 120
        import_project(item(name=long), existing)
        renamed = import_project(item(name=long), existing)
        assert len(renamed.name) <= 120 and renamed.name.endswith('(imported)') and renamed.error is None


def test_a_failure_leaves_nothing_behind(make):
    app = make(FailingImport(fail_on={1}))
    with app.test_request_context('/'):
        result = import_project(item(), set())
        assert result.pid is None and 'task tracker' in result.error
        assert project_paths(root()) == []
        assert [p for p in root().iterdir() if p.name.startswith(('.deleting', '.onboard'))] == []


def test_other_projects_continue_after_a_failure(make):
    app = make(FailingImport(fail_on={2}))
    with app.test_request_context('/'):
        existing = existing_names()
        results = [import_project(item(name=f'P{n}', index=n), existing) for n in range(3)]
        assert [r.error is None for r in results] == [True, False, True]
        assert sorted(summary_name for summary_name in existing_names()) == ['p0', 'p2']


def test_a_failure_while_writing_notes_leaves_nothing_behind(make, monkeypatch):
    app = make()
    with app.test_request_context('/'):
        repo = app.extensions['charter'].notes
        monkeypatch.setattr(repo, 'create', lambda *a, **k: (_ for _ in ()).throw(OSError('disk full')))
        result = import_project(item(), set())
        assert result.pid is None and result.error and project_paths(root()) == []


@pytest.mark.parametrize('name', ['../../etc/passwd', '<script>alert(1)</script>', '!!!', '日本語', 'a/b\\c', '.hidden',
                                  'CON', ' ' * 3 + 'x', 'x' * 120])
def test_imported_project_ids_are_valid_slugs(make, name):
    app = make()
    with app.test_request_context('/'):
        result = import_project(item(name=name), set())
        assert result.error is None and is_slug(result.pid)
        assert (root() / result.pid / 'project.json').exists() and len(list(root().glob('*/project.json'))) == 1
