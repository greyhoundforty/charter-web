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
    assert (kept['project'], kept['task']) == ('acme', 'task-1')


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


# --- fixes from the whole-branch review ---

def test_one_hostile_file_does_not_stop_other_files(store, inbox_dir):
    store.folder.parent.mkdir()
    (inbox_dir / 'meetings-2026-12-13.json').write_text('[' * 200000 + ']' * 200000)
    write(inbox_dir, 'meetings-2026-12-14.json', items=[meeting(id='x\ud800y', title='t\ud800'), meeting(id='ok')])
    assert store.import_folder(inbox_dir) == 2
    assert store.import_folder(inbox_dir) == 0
    for stored in store.all().values():
        stored['title'].encode('utf-8')                      # a lone surrogate must not survive


def test_unreadable_file_is_retried_even_if_unchanged(store, inbox_dir, monkeypatch):
    store.folder.parent.mkdir()
    write(inbox_dir)
    real = meetings.parse_file
    calls = []

    def flaky(path, log=None):
        calls.append(path)
        if len(calls) == 1:
            raise OSError('cloud-only placeholder')
        return real(path)

    monkeypatch.setattr(meetings, 'parse_file', flaky)
    assert store.import_folder(inbox_dir) == 0
    assert store.import_folder(inbox_dir) == 1


def test_utc_times_convert_to_the_files_time_zone(tmp_path):
    items = [meeting(id='late', start='2026-12-15T00:30:00.0000000Z', end='2026-12-15T01:30:00Z'),
             meeting(id='local', start='2026-12-14T09:00:00')]
    path = write(tmp_path, items=items)
    got = {m['id']: m for m in meetings.parse_file(path)}
    assert (got['late']['start'], got['late']['end'], got['late']['day']) == (
        '2026-12-14T19:30:00', '2026-12-14T20:30:00', '2026-12-14')
    assert got['local']['start'] == '2026-12-14T09:00:00'


def test_utc_time_with_unknown_zone_is_kept_as_written(tmp_path):
    path = write(tmp_path, items=[meeting(start='2026-12-15T00:30:00Z')], timezone='Not/AZone')
    assert meetings.parse_file(path)[0]['day'] == '2026-12-15'


def test_moved_meeting_updates_schedule_but_keeps_choices(store, inbox_dir):
    store.folder.parent.mkdir()
    path = write(inbox_dir)
    store.import_folder(inbox_dir)
    key = meetings.meeting_key('AAMk-1')
    store.assign(key, 'acme')
    store.link(key, task='task-1')
    write(inbox_dir, items=[meeting(start='2026-12-15T10:00:00', end='2026-12-15T11:00:00', title='Moved')])
    bump(path)
    assert store.import_folder(inbox_dir) == 0
    got = store.all()[key]
    assert (got['day'], got['title'], got['project'], got['task']) == ('2026-12-15', 'Moved', 'acme', 'task-1')


def test_attendees_string_is_split_on_semicolons(tmp_path):
    path = write(tmp_path, items=[meeting(attendees='a@x.com; b@y.com;')])
    assert meetings.parse_file(path)[0]['attendees'] == ['a@x.com', 'b@y.com']


def test_note_title_fits_the_note_limit_and_agenda_cannot_load_images():
    long = dict(meeting(title='T' * 200, body='![x](https://t.example/p.png) ```` end'), day='2026-12-14', end='',
                location='', attendees=['![e](https://t.example/e.png) <x@y.com>'])
    title, body = meetings.note_for(long)
    assert len(title) <= 200
    assert '![e]' not in body and '\\!\\[e\\]' in body                  # one-line fields are escaped
    fence = max(__import__('re').findall(r'`+', body), key=len)
    assert len(fence) >= 5 and body.count(fence) == 2                   # the agenda sits in a longer fence


def test_unassign_and_restore(store, inbox_dir):
    key = load(store, inbox_dir)
    store.assign(key, 'acme')
    store.link(key, task='task-1', note='n1')
    store.unassign(key)
    got = store.all()[key]
    assert (got['project'], got['task'], got['note']) == ('', '', '')
    assert [m['key'] for m in store.inbox(PROJECTS)] == [key]
    store.dismiss(key)
    assert store.inbox(PROJECTS) == [] and [m['key'] for m in store.dismissed()] == [key]
    store.restore(key)
    assert [m['key'] for m in store.inbox(PROJECTS)] == [key]


def test_reassigning_to_another_project_clears_old_links(store, inbox_dir):
    key = load(store, inbox_dir)
    store.assign(key, 'acme')
    store.link(key, task='task-1')
    store.assign(key, 'beta')
    assert store.all()[key]['task'] == ''
    store.assign(key, 'beta')
    store.link(key, task='task-2')
    store.assign(key, 'beta')                       # same project: links stay
    assert store.all()[key]['task'] == 'task-2'


# --- minors from the review ---

def test_cancelled_meetings_are_not_imported(tmp_path):
    path = write(tmp_path, items=[meeting(id='gone', isCancelled=True), meeting(id='kept', isCancelled=False)])
    assert [m['id'] for m in meetings.parse_file(path)] == ['kept']


def test_suggest_matches_whole_words_only():
    rules = dict(series={}, keywords={'acme': ['cloud', 'ai']})
    assert meetings.suggest(dict(series='', title='Clouds forecast'), {'acme': 'Acme'}, rules) is None
    assert meetings.suggest(dict(series='', title='Cloud workshop'), {'acme': 'Acme'}, rules) == 'acme'
    assert meetings.suggest(dict(series='', title='AI workshop'), {'acme': 'Acme'}, rules) is None   # too short
    assert meetings.suggest(dict(series='', title='Edit it today'), {'it': 'IT'}, {}) is None     # too short to match
    assert meetings.suggest(dict(series='', title='Acmeville visit'), {'acme': 'Acme'}, {}) is None


def test_short_keywords_are_not_remembered(store, inbox_dir):
    key = load(store, inbox_dir)
    store.assign(key, 'acme', keyword='ai')
    assert store._rules().read()['keywords'] == {}


def test_suggest_uses_attendee_domains():
    projects = {'acme': 'Acme Corp', 'beta': 'Beta Labs'}
    m = dict(series='', title='Weekly sync', attendees=['Sam <sam@acme.com>'])
    assert meetings.suggest(m, projects, {}) == 'acme'
    assert meetings.suggest(dict(m, attendees=['x@notacme.com', 'y@mail.example.org']), projects, {}) is None
    assert meetings.suggest(dict(m, attendees=['z@eu.beta.io']), projects, {}) == 'beta'


def test_inbox_is_newest_first_and_dismiss_all_only_touches_the_inbox(store, inbox_dir):
    items = [meeting(id='a', start='2026-12-14T09:00:00'), meeting(id='b', start='2026-12-15T09:00:00'),
             meeting(id='c', start='2026-12-13T09:00:00')]
    load(store, inbox_dir, items)
    keys = {m['id']: k for k, m in store.all().items()}
    assert [m['id'] for m in store.inbox(PROJECTS)] == ['b', 'a', 'c']
    store.assign(keys['a'], 'acme')
    assert store.dismiss_all(PROJECTS) == 2
    assert store.inbox(PROJECTS) == [] and store.all()[keys['a']]['project'] == 'acme'
    assert not store.all()[keys['a']]['dismissed']


def test_suggest_matches_the_first_word_of_a_project_name():
    projects = {'fin': 'FinWebTech-Renewal', 'cock': 'Cockroach Labs', 'it': 'IT Ops'}
    def title(text):
        return dict(series='', title=text, attendees=[])

    assert meetings.suggest(title('FinWebTech Migration Options with Primaryio'), projects, {}) == 'fin'
    assert meetings.suggest(title('cockroach sync'), projects, {}) == 'cock'
    assert meetings.suggest(title('Finweb talk'), projects, {}) is None                       # whole words only
    assert meetings.suggest(title('Debug it now'), projects, {}) is None                      # 'IT' is too short


def test_first_word_shared_by_two_projects_is_not_suggested():
    projects = {'a': 'American Tall Trees', 'b': 'American Tall Trees'}
    assert meetings.suggest(dict(series='', title='American kickoff', attendees=[]), projects, {}) is None
    assert meetings.suggest(dict(series='', title='x', attendees=['p@american.com']), projects, {}) is None
    both = {'a': 'American Tall Trees', 'b': 'Bitam'}
    assert meetings.suggest(dict(series='', title='American kickoff', attendees=[]), both, {}) == 'a'


@pytest.mark.parametrize('title, guess', [
    ('Acme: network design review', 'Acme'),
    ('[EXTERNAL] Re: Foodirect - PVS', 'Foodirect'),
    ('FinWebTech Migration Options with Primaryio', 'FinWebTech Migration Options'),
    ('Kronos and IBM follow up meeting', 'Kronos and IBM follow up meeting'),
    ('Fwd: Cockroach Labs | weekly', 'Cockroach Labs'),
    ('Meeting with Acme', 'Acme'),
    ('Sync with Acme Corp: weekly', 'Acme Corp'),
    ('Standup 10:30', 'Standup 10:30'),
    ('Acme\tKick:  off', 'Acme Kick'),
    ('  Acme   Corp   review ', 'Acme Corp review'),
    ('', ''),
    ('Re: ', ''),
    ('x' * 300, 'x' * 60),
])
def test_guess_project_name(title, guess):
    assert meetings.guess_project_name(title) == guess


def test_guess_project_name_is_fast_on_hostile_titles():
    import time
    start = time.perf_counter()
    for hostile in (' ' * 20000, '[' * 20000, 'Re: ' * 5000, ' -' * 10000, ' wit' * 5000):
        meetings.guess_project_name(hostile)
    assert time.perf_counter() - start < 1
