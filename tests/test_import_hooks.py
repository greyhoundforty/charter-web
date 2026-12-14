import shutil

import pytest
from fakes import FakeTracker

from app import Settings, create_app
from beads import BeadsCLI
from notes import NoteRepo
from web.projects import create_project
from web.tags import remember_tags, tag_directory


@pytest.fixture
def app(tmp_path):
    app = create_app(Settings(tmp_path / 'data'), FakeTracker())
    app.testing = True
    return app


def test_note_create_keeps_a_given_date_and_defaults_to_now(tmp_path):
    (tmp_path / 'notes').mkdir()
    repo = NoteRepo()
    dated = repo.create(tmp_path, 'Kickoff', 'body', created='2026-11-02T15:00:00.000000+00:00')
    undated = repo.create(tmp_path, 'Now', 'body')
    notes = {n['id']: n for n in repo.list(tmp_path)}
    assert notes[dated]['created'] == notes[dated]['updated'] == '2026-11-02T15:00:00.000000+00:00'
    assert notes[undated]['created'].startswith('20') and notes[undated]['created'] > '2026-12-01'


def test_fake_tracker_import_keeps_fields():
    tracker = FakeTracker()
    rows = [dict(title='A', issue_type='task', priority=2, status='closed', created_at='2026-11-03T09:00:00Z',
                 closed_at='2026-11-10T16:30:00Z', description='Section: X'),
            dict(title='B', issue_type='task', priority=2, status='open', created_at='2026-11-04T09:00:00Z',
                 due_at='2027-01-12T15:00:00Z')]
    tracker.import_issues(None, rows)
    assert [i['title'] for i in tracker.issues] == ['A', 'B'] and tracker.calls == ['import_issues']
    assert tracker.issues[0]['closed_at'] == '2026-11-10T16:30:00Z'
    assert tracker.issues[1]['due_at'] == '2027-01-12T15:00:00Z'
    assert all(i['id'].startswith('task-') for i in tracker.issues)
    tracker.fail = True
    from errors import TrackerUnavailable
    with pytest.raises(TrackerUnavailable):
        tracker.import_issues(None, rows)


def test_create_project_adds_links_and_extra_labels(app):
    with app.test_request_context('/'):
        pid = create_project('Acme', links={'IBM Sales Cloud': 'https://isc.example.org/1',
                                            'OneDrive folder': 'https://onedrive.example.org/acme'})
        import json
        links = json.loads((app.config['CHARTER'].data_dir / pid / 'links.json').read_text())
    assert links['IBM Sales Cloud'] == 'https://isc.example.org/1' and links['OneDrive folder'].startswith('https://onedrive')
    assert 'GTM Navigator' in links and links['GTM Navigator'] == ''                    # template labels stay


def test_create_project_without_links_is_unchanged(app):
    with app.test_request_context('/'):
        pid = create_project('Plain')
        import json
        assert set(json.loads((app.config['CHARTER'].data_dir / pid / 'links.json').read_text()).values()) == {''}


def test_remember_tags_adds_only_new_ones(app):
    with app.test_request_context('/'):
        remember_tags(['powervs'])
        before = dict(tag_directory())
        before['powervs'] = 'https://custom.example.org/'
        from web.tags import tag_doc
        tag_doc().write(before)
        remember_tags(['powervs', 'vpc'])
        after = tag_directory()
    assert after['powervs'] == 'https://custom.example.org/' and 'vpc' in after and 'q=vpc' in after['vpc']


@pytest.mark.integration
@pytest.mark.skipif(shutil.which('bd') is None, reason='bd is not installed')
def test_real_bd_import_keeps_dates(tmp_path):
    from engagements import calendar_context
    project = tmp_path / 'p'
    (project / 'tasks').mkdir(parents=True)
    cli = BeadsCLI()
    cli.init(project)
    cli.import_issues(project, [
        dict(title='Planned', issue_type='task', priority=2, status='open', created_at='2026-11-04T09:00:00Z',
             due_at='2027-01-12T15:00:00Z'),
        dict(title='Done', issue_type='task', priority=2, status='closed', created_at='2026-11-03T09:00:00Z',
             closed_at='2026-11-10T16:30:00Z', description='Section: Mapping'),
    ])
    issues = {i['title']: i for i in cli.list_all(project)}
    assert issues['Planned']['due_at'] == '2027-01-12T15:00:00Z' and issues['Planned']['status'] == 'open'
    assert issues['Done']['created_at'] == '2026-11-03T09:00:00Z'
    assert issues['Done']['closed_at'] == '2026-11-10T16:30:00Z'
    assert issues['Done']['description'] == 'Section: Mapping'
    cal = calendar_context(list(issues.values()), month='2026-11', tz=None)
    days = {item['day'].isoformat() for week in cal['weeks'] for cell in week for item in cell['tasks']}
    assert '2026-11-10' in days
