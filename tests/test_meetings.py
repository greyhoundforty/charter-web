import json
import os
import re

import pytest

import meetings
from app import Settings


def meeting(**over):
    base = dict(id='AAMk-1', series='S1', title='Acme: design review', start='2026-12-14T14:00:00',
                end='2026-12-14T15:00:00', location='Teams', organizer='A <a@example.com>',
                attendees=['A <a@example.com>'], body='Agenda')
    return {**base, **over}


def write(folder, name='meetings-2026-12-14.json', items=None, **over):
    doc = dict(version=1, date='2026-12-14', generated='2026-12-14T11:00:00Z', timezone='America/New_York',
               meetings=[meeting()] if items is None else items)
    path = folder / name
    path.write_text(json.dumps({**doc, **over}))
    return path


def test_parse_reads_meetings(tmp_path):
    found = meetings.parse_file(write(tmp_path))
    assert len(found) == 1
    m = found[0]
    assert (m['id'], m['series'], m['title'], m['day']) == ('AAMk-1', 'S1', 'Acme: design review', '2026-12-14')
    assert m['attendees'] == ['A <a@example.com>'] and m['body'] == 'Agenda'


def test_parse_accepts_utf8_bom(tmp_path):
    path = write(tmp_path)
    path.write_bytes(b'\xef\xbb\xbf' + path.read_bytes())
    assert len(meetings.parse_file(path)) == 1


def test_parse_rejects_bad_json_and_wrong_version(tmp_path):
    bad = tmp_path / 'meetings-2026-12-14.json'
    bad.write_text('{not json')
    with pytest.raises(ValueError):
        meetings.parse_file(bad)
    with pytest.raises(ValueError):
        meetings.parse_file(write(tmp_path, version=2))
    with pytest.raises(ValueError):
        meetings.parse_file(write(tmp_path, items='nope'))


def test_parse_drops_meeting_without_id_or_bad_start_but_keeps_others(tmp_path):
    items = [meeting(id=''), meeting(id='b', start='tomorrow'), meeting(id=None), 'junk', meeting(id='ok')]
    assert [m['id'] for m in meetings.parse_file(write(tmp_path, items=items))] == ['ok']


def test_parse_clamps_long_text_and_attendees(tmp_path):
    items = [meeting(title='t' * 999, body='b' * 99999, location='l' * 999, attendees=[f'p{i}' for i in range(500)])]
    m = meetings.parse_file(write(tmp_path, items=items))[0]
    assert len(m['title']) == 200 and len(m['body']) == 5000 and len(m['location']) == 300
    assert len(m['attendees']) == 50


def test_parse_refuses_huge_file(tmp_path):
    path = tmp_path / 'meetings-2026-12-14.json'
    path.write_text(' ' * (5 * 1024 * 1024 + 1))
    with pytest.raises(ValueError):
        meetings.parse_file(path)


def test_meeting_key_is_stable_32_hex():
    key = meetings.meeting_key('AAMk-1=/+')
    assert re.fullmatch(r'[0-9a-f]{32}', key) and key == meetings.meeting_key('AAMk-1=/+')
    assert key != meetings.meeting_key('AAMk-2')


def test_settings_reads_meetings_dir_from_env(tmp_path, monkeypatch):
    monkeypatch.delenv('CHARTER_MEETINGS_DIR', raising=False)
    assert Settings.from_env().meetings_dir is None
    monkeypatch.setenv('CHARTER_MEETINGS_DIR', '  ')
    assert Settings.from_env().meetings_dir is None
    monkeypatch.setenv('CHARTER_MEETINGS_DIR', str(tmp_path))
    assert Settings.from_env().meetings_dir == tmp_path.resolve()
    assert os.path.isabs(str(Settings.from_env().meetings_dir))


def bump(path):
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))


@pytest.fixture
def store(tmp_path):
    return meetings.MeetingStore(tmp_path / 'data')


@pytest.fixture
def inbox_dir(tmp_path):
    folder = tmp_path / 'onedrive'
    folder.mkdir()
    return folder


def test_import_adds_new_meetings(store, inbox_dir):
    (store.folder.parent).mkdir()
    write(inbox_dir)
    assert store.import_folder(inbox_dir) == 1
    stored = store.all()[meetings.meeting_key('AAMk-1')]
    assert stored['title'] == 'Acme: design review' and stored['project'] == '' and not stored['dismissed']


def test_import_twice_adds_nothing_and_keeps_links(store, inbox_dir):
    store.folder.parent.mkdir()
    path = write(inbox_dir)
    store.import_folder(inbox_dir)
    key = meetings.meeting_key('AAMk-1')
    with store._doc().edit() as doc:
        doc['meetings'][key].update(project='acme', task='task-1')
    write(inbox_dir, items=[meeting(title='Renamed')])
    bump(path)
    assert store.import_folder(inbox_dir) == 0
    kept = store.all()[key]
    assert (kept['project'], kept['task'], kept['title']) == ('acme', 'task-1', 'Acme: design review')


def test_same_meeting_in_two_files_is_stored_once(store, inbox_dir):
    store.folder.parent.mkdir()
    write(inbox_dir, 'meetings-2026-12-14.json')
    write(inbox_dir, 'meetings-2026-12-15.json')
    assert store.import_folder(inbox_dir) == 1 and len(store.all()) == 1


def test_missing_folder_imports_nothing(store, tmp_path):
    store.folder.parent.mkdir()
    assert store.import_folder(tmp_path / 'not-there') == 0


def test_bad_file_is_skipped_and_good_file_still_imports(store, inbox_dir):
    store.folder.parent.mkdir()
    (inbox_dir / 'meetings-2026-12-13.json').write_text('{oops')
    write(inbox_dir)
    assert store.import_folder(inbox_dir) == 1


def test_changed_bad_file_is_retried(store, inbox_dir):
    store.folder.parent.mkdir()
    path = inbox_dir / 'meetings-2026-12-14.json'
    path.write_text('{oops')
    assert store.import_folder(inbox_dir) == 0
    assert store.import_folder(inbox_dir) == 0          # unchanged: not read again
    write(inbox_dir)
    bump(path)
    assert store.import_folder(inbox_dir) == 1


PROJECTS = {'acme': 'Acme Corp', 'beta': 'Beta Labs'}


def test_suggest_prefers_series_then_keyword_then_name():
    rules = dict(series={'S1': 'beta'}, keywords={'beta': ['review']})
    m = dict(series='S1', title='Acme Corp review')
    assert meetings.suggest(m, PROJECTS, rules) == 'beta'                  # series beats everything
    assert meetings.suggest(dict(m, series=''), PROJECTS, rules) == 'beta'  # keyword beats the name
    assert meetings.suggest(dict(m, series='', title='Acme Corp sync'), PROJECTS, rules) == 'acme'
    assert meetings.suggest(dict(m, series='', title='Weekly sync'), PROJECTS, rules) is None


def test_suggest_ignores_deleted_project_rule():
    rules = dict(series={'S1': 'gone'}, keywords={'gone': ['sync']})
    assert meetings.suggest(dict(series='S1', title='sync'), PROJECTS, rules) is None


def load(store, inbox_dir, items=None):
    store.folder.parent.mkdir(exist_ok=True)
    write(inbox_dir, items=items)
    store.import_folder(inbox_dir)
    return next(iter(store.all()))


def test_assign_remembers_series_for_later_meetings(store, inbox_dir):
    key = load(store, inbox_dir)
    store.assign(key, 'beta', keyword=' Design ')
    again = meeting(id='next-week', title='Weekly sync')
    write(inbox_dir, 'meetings-2026-12-21.json', items=[again])
    store.import_folder(inbox_dir)
    waiting = store.inbox(PROJECTS)
    assert [m['title'] for m in waiting] == ['Weekly sync'] and waiting[0]['suggestion'] == 'beta'
    assert store.all()[key]['project'] == 'beta'
    store.assign(key, 'beta', keyword='design')                              # no duplicate keyword
    assert store._rules().read()['keywords'] == {'beta': ['design']}


def test_assign_unknown_meeting_raises_notfound(store):
    store.folder.parent.mkdir()
    with pytest.raises(meetings.NotFound):
        store.assign('0' * 32, 'acme')


def test_inbox_excludes_dismissed_and_assigned(store, inbox_dir):
    key = load(store, inbox_dir, [meeting(id='a'), meeting(id='b'), meeting(id='c')])
    keys = sorted(store.all())
    store.assign(keys[0], 'acme')
    store.dismiss(keys[1])
    assert [m['key'] for m in store.inbox(PROJECTS)] == [keys[2]]
    assert key in keys


def test_assignment_to_deleted_project_returns_to_inbox(store, inbox_dir):
    key = load(store, inbox_dir)
    store.assign(key, 'acme')
    assert store.inbox(PROJECTS) == []
    assert [m['key'] for m in store.inbox({'beta': 'Beta Labs'})] == [key]


def test_for_project_and_by_day(store, inbox_dir):
    items = [meeting(id='a', start='2026-12-14T15:00:00'), meeting(id='b', start='2026-12-14T09:00:00'),
             meeting(id='c', start='2026-12-15T09:00:00')]
    load(store, inbox_dir, items)
    for key in store.all():
        store.assign(key, 'acme')
    mine = store.for_project('acme')
    assert len(mine) == 3 and store.for_project('beta') == []
    days = meetings.by_day(mine)
    assert [d.isoformat() for d in days] == ['2026-12-14', '2026-12-15']
    assert [m['id'] for m in days[meetings.date(2026, 12, 14)]] == ['b', 'a']


def test_link_records_task_and_note(store, inbox_dir):
    key = load(store, inbox_dir)
    store.link(key, task='task-1')
    store.link(key, note='n1')
    got = store.all()[key]
    assert (got['task'], got['note']) == ('task-1', 'n1')
