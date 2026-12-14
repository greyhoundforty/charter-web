"""Fixes from the whole-branch review of the import feature."""
import os
import threading
import time

import pytest
from export_bundle import EXPORT_DATE, bundle, project
from fakes import FakeTracker

import importer
import web.imports as imports_module
from app import Settings, create_app
from web.common import project_paths, root
from web.imports import import_project
from workspace import sweep_onboarding


class SlowTracker(FakeTracker):
    def __init__(self, delay=0.0, seen=None):
        super().__init__()
        self.delay, self.seen = delay, seen

    def import_issues(self, project, rows):
        if self.seen is not None:
            self.seen.append([p.name for p in project_paths(root())])
        time.sleep(self.delay)
        super().import_issues(project, rows)


@pytest.fixture
def make(tmp_path):
    def build(tracker=None):
        app = create_app(Settings(tmp_path / 'data'), tracker or FakeTracker())
        app.testing = True
        return app
    return build


def stage_file(client, *projects):
    import io
    response = client.post('/import', data={'file': (io.BytesIO(bundle(*projects)), 'e.json')},
                           content_type='multipart/form-data')
    assert response.status_code == 302
    return response.headers['Location']


def names(client):
    import re
    return sorted(re.findall(r'class="cardname"[^>]*title="([^"]*)"', client.get('/').get_data(as_text=True)))


def mapped(**overrides):
    return importer.map_project(project(**overrides), 0, EXPORT_DATE)


# ---- C1: two confirmations at once -------------------------------------------------------------------------------

def test_two_confirmations_at_once_import_each_project_once(make):
    app = make(SlowTracker(delay=0.3))
    location = stage_file(app.test_client(), project('Alpha'), project('Beta'))
    statuses = []

    def confirm():
        statuses.append(app.test_client().post(location, data={'project': ['0', '1']}).status_code)

    threads = [threading.Thread(target=confirm) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert names(app.test_client()) == ['Alpha', 'Beta']
    assert statuses.count(200) >= 1 and set(statuses) <= {200, 302, 404}


def test_each_project_is_marked_done_as_it_finishes(make, monkeypatch):
    app = make()
    web = app.test_client()
    location = stage_file(web, project('One'), project('Two'), project('Three'))
    calls = []
    real = importer.Stage.mark_done

    def spy(self, token, indexes):
        calls.append(list(indexes))
        real(self, token, indexes)

    monkeypatch.setattr(importer.Stage, 'mark_done', spy)
    web.post(location, data={'project': ['0', '1', '2']})
    assert calls == [[0], [1], [2]]


def test_marking_done_does_not_expire_a_staged_file_mid_run(tmp_path):
    stage = importer.Stage(tmp_path)
    token = stage.save(b'x')
    old = time.time() - 25 * 3600
    for path in stage.folder.iterdir():
        os.utime(path, (old, old))
    stage.mark_done(token, [1])                                     # no NotFound, no deletion
    assert (stage.folder / f'{token}.json').exists()


def test_the_lock_file_goes_with_the_upload(tmp_path):
    stage = importer.Stage(tmp_path)
    token = stage.save(b'x')
    with stage.exclusive(token):
        pass
    assert (stage.folder / f'{token}.lock').exists()
    stage.delete(token)
    assert sorted(p.name for p in stage.folder.iterdir()) == []


def test_sweep_also_removes_old_temporary_and_lock_files(tmp_path):
    stage = importer.Stage(tmp_path)
    stage.folder.mkdir(parents=True)
    old = time.time() - 25 * 3600
    for name in ('.tmp-abc', f'{"a" * 32}.lock'):
        (stage.folder / name).write_text('')
        os.utime(stage.folder / name, (old, old))
    stage.sweep()
    assert list(stage.folder.iterdir()) == []


# ---- I1: a half-made project is never visible, and batches are sized by work -----------------------------------

def test_the_project_is_invisible_until_everything_is_in_it(make):
    seen = []
    app = make(SlowTracker(seen=seen))
    with app.test_request_context('/'):
        result = import_project(mapped(name='Whole'), set())
        assert result.error is None and seen == [[]]                 # nothing was listed while tasks were imported
        assert len(project_paths(root())) == 1


def test_a_process_that_dies_mid_import_leaves_no_project(make, monkeypatch):
    app = make()
    with app.test_request_context('/'):
        repo = app.extensions['charter'].notes
        monkeypatch.setattr(repo, 'create', lambda *a, **k: (_ for _ in ()).throw(SystemExit('killed')))
        with pytest.raises(SystemExit):
            import_project(mapped(), set())
        assert project_paths(root()) == [] and [p for p in root().iterdir() if p.name.startswith('.onboard')] == []


def test_leftover_onboarding_folders_are_swept_at_startup(tmp_path):
    data = tmp_path / 'data'
    old, fresh = data / '.onboard-old1', data / '.onboard-fresh'
    for folder in (old, fresh):
        (folder / 'p' / 'notes').mkdir(parents=True)
    ago = time.time() - 2 * 3600
    os.utime(old, (ago, ago))
    assert sweep_onboarding(data) == 1
    assert not old.exists() and fresh.exists()
    create_app(Settings(data), FakeTracker())                           # create_app sweeps too
    assert fresh.exists()


def test_a_batch_stops_when_the_time_budget_is_spent(make, monkeypatch):
    monkeypatch.setattr(imports_module, 'BUDGET_SECONDS', 0)
    app = make()
    web = app.test_client()
    location = stage_file(web, *[project(f'P{n}') for n in range(4)])
    page = web.post(location, data={'project': ['0', '1', '2', '3']}).get_data(as_text=True)
    assert len(names(web)) == 1 and '3 more selected projects are waiting' in page
    web.post(location, data={'project': ['1', '2', '3']})
    assert len(names(web)) == 2


def test_a_batch_stops_when_the_row_budget_is_spent(make, monkeypatch):
    monkeypatch.setattr(imports_module, 'ROW_BUDGET', 5)
    app = make()
    web = app.test_client()
    location = stage_file(web, *[project(f'P{n}') for n in range(3)])
    web.post(location, data={'project': ['0', '1', '2']})
    assert len(names(web)) == 1                                          # each project holds 5 tasks and 2 notes


# ---- I2: nothing about a meeting or a section is lost --------------------------------------------------------------

def test_meetings_and_sections_are_in_the_details_note():
    text = mapped().details
    assert '## Meetings' in text and 'Design review' in text and 'Reviewed the design with the team.' in text
    assert 'Sam Rivera' in text and '2026-11-12' in text and 'held' in text and 'scheduled' in text
    assert 'Weekly status call' in text and '2027-01-12' in text
    assert '## Task sections' in text and 'Mapping' in text and 'Map workloads' in text


def test_a_summaryless_meeting_still_appears_in_the_details_note():
    item = mapped(raw=None, name='Sample', tasks=[], notes=[], checkpoints=[], contacts=[], appliedPlaybooks=[],
                  engagements=[dict(date='2026-12-02T18:00:00Z', summary='', contactNames=[])])
    assert '2026-12-02' in item.details and 'Meeting' in item.details


def test_meeting_text_in_the_details_note_is_escaped_and_one_line():
    evil = dict(date='2026-12-02T18:00:00Z', summary='<script>x</script>\n# heading\n![i](http://evil/p.png)',
                contactNames=['a\n---\nb'], title='[t](http://evil)')
    text = mapped(engagements=[evil]).details
    assert '<script>' not in text and '![' not in text and '](http://evil' not in text and '\n---\n' not in text


# ---- I3: tags are limited and quick ----------------------------------------------------------------------------------

def test_tags_are_capped_and_fast():
    started = time.perf_counter()
    item = mapped(tags=[f'tag{n}' for n in range(40000)] + ['', 5, None] * 1000)
    assert time.perf_counter() - started < 1.0
    assert len(item.tags) == 50 and item.tags[0] == 'tag0'
    assert sum('tag' in w.lower() for w in item.warnings) <= 3


# ---- I4: warnings are grouped, capped, and the page stays small --------------------------------------------------

def test_repeated_date_warnings_are_grouped():
    tasks = [dict(title=f't{n}', isCompleted=False) for n in range(2000)]
    item = mapped(tasks=tasks, engagements=[])
    assert len(item.warnings) <= 3
    assert any('2000' in w or '2,000' in w for w in item.warnings)
    assert all(t['created_at'].endswith('Z') for t in item.tasks)


def test_warnings_are_capped_with_a_note_about_the_rest():
    tasks = [dict(createdAt=EXPORT_DATE) for _ in range(500)] + [dict(title='x' * 300, createdAt=EXPORT_DATE)] * 500
    item = mapped(tasks=tasks, notes=[dict(title='n' * 300, content='c', createdAt=EXPORT_DATE)] * 500, engagements=[])
    assert len(item.warnings) <= 52 and any('more warnings' in w for w in item.warnings)


def test_a_preview_of_a_noisy_project_stays_small(make):
    app = make()
    web = app.test_client()
    noisy = project('Noisy', tasks=[dict(title=f't{n}', isCompleted=False) for n in range(2000)],
                    notes=[dict(title=None, content='x') for _ in range(2000)])
    page = web.get(stage_file(web, noisy)).get_data(as_text=True)
    assert len(page) < 60_000


def test_a_file_with_too_many_items_in_total_is_refused():
    many = project('Big', tasks=[dict(title='t', isCompleted=False, createdAt=EXPORT_DATE)] * 2000)
    with pytest.raises(Exception, match='100,000'):
        importer.load(bundle(*[dict(many) for _ in range(60)]))
    assert len(importer.load(bundle(*[dict(many) for _ in range(40)])).projects) == 40


def test_the_fallback_date_wording_is_honest_without_an_export_date():
    item = importer.map_project(project(tasks=[dict(title='t', isCompleted=False)], engagements=[]), 0, '')
    assert any('today' in w for w in item.warnings) and not any('export date' in w for w in item.warnings)
