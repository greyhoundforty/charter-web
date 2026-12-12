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
