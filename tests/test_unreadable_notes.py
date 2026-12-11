import re

import pytest
from fakes import FakeTracker

from app import Settings, create_app
from errors import StorageError
from notes import NoteRepo, format_note

GOOD = '1' * 32
CID = 'a' * 32

DAMAGED = {
    'garbage': b'this is not a note at all',
    'empty': b'',
    'header only, no blank line': b'<!-- {"title": "T"} -->',
    'list header': b'<!-- [1, 2, 3] -->\n\nbody',
    'string header': b'<!-- "just a string" -->\n\nbody',
    'number header': b'<!-- 42 -->\n\nbody',
    'null header': b'<!-- null -->\n\nbody',
    'broken json': b'<!-- {"title": "T", -->\n\nbody',
    'invalid utf-8': b'\xff\xfe\x00 garbage \xc3\x28',
    'huge integer': b'<!-- {"title": "T", "n": ' + b'9' * 5000 + b'} -->\n\nbody',
    'deeply nested': b'<!-- ' + b'[' * 200_000 + b' -->\n\nbody',
}


@pytest.fixture
def project(tmp_path):
    (tmp_path / 'notes').mkdir()
    return tmp_path


@pytest.fixture
def repo():
    return NoteRepo()


def write(project, name, content):
    (project / 'notes' / f'{name}.md').write_bytes(content)


# ---- the repository ------------------------------------------------------------------------------------------

@pytest.mark.parametrize('damage', DAMAGED.values(), ids=DAMAGED.keys())
def test_a_damaged_file_is_listed_as_a_placeholder_and_the_good_notes_survive(repo, project, damage, caplog):
    good = repo.create(project, 'Good note', 'fine')
    write(project, CID, damage)
    with caplog.at_level('WARNING', logger='charter.notes'):
        notes = repo.list(project)
    assert [n['id'] for n in notes] == [good, CID]                              # placeholders sort last
    placeholder = notes[1]
    assert placeholder['unreadable'] is True and placeholder['file'] == f'{CID}.md'
    assert placeholder['title'] == 'Unreadable note' and placeholder['body'] == ''
    assert 'Unreadable note' in caplog.text and f'{CID}.md' in caplog.text


def test_several_damaged_files_and_good_ones_in_any_mix(repo, project):
    ids = [repo.create(project, f'Note {n}', 'x') for n in range(3)]
    for n, damage in enumerate(DAMAGED.values()):
        write(project, f'{n:032x}', damage)
    listed = repo.list(project)
    assert len(listed) == 3 + len(DAMAGED)
    assert [n['id'] for n in listed[:3]] == sorted(ids, key=lambda i: repo.read(project, i)['updated'], reverse=True)
    assert all(n.get('unreadable') for n in listed[3:])


def test_a_note_missing_its_timestamps_is_still_readable_and_listed_normally(repo, project):
    write(project, CID, format_note(dict(title='No stamps'), 'still here').encode())
    [note] = repo.list(project)
    assert note['title'] == 'No stamps' and 'unreadable' not in note and note['body'] == 'still here'


def test_symlinked_notes_are_still_skipped(repo, project, tmp_path_factory):
    outside = tmp_path_factory.mktemp('outside') / 'n.md'
    outside.write_bytes(DAMAGED['garbage'])
    (project / 'notes' / f'{CID}.md').symlink_to(outside)
    assert repo.list(project) == []


@pytest.mark.parametrize('damage', DAMAGED.values(), ids=DAMAGED.keys())
def test_opening_or_saving_a_damaged_note_is_a_clear_storage_error_not_a_traceback(repo, project, damage):
    write(project, CID, damage)
    for action in (lambda: repo.read(project, CID), lambda: repo.update(project, CID, 'T', 'b', 'v')):
        with pytest.raises(StorageError, match=rf'{CID}\.md could not be read') as caught:
            action()
        assert caught.value.status == 500


def test_a_damaged_note_is_left_untouched_by_a_failed_save(repo, project):
    write(project, CID, DAMAGED['garbage'])
    with pytest.raises(StorageError):
        repo.update(project, CID, 'T', 'b', 'v')
    assert (project / 'notes' / f'{CID}.md').read_bytes() == DAMAGED['garbage']


@pytest.mark.parametrize('version', ['', None])
def test_a_note_without_an_updated_stamp_can_be_saved_and_is_healed(repo, project, version):
    write(project, CID, format_note(dict(title='Old'), 'old body').encode())
    repo.update(project, CID, 'New', 'new body', version)
    note = repo.read(project, CID)
    assert (note['title'], note['body']) == ('New', 'new body') and note['updated']


def test_a_stale_version_still_conflicts_for_a_note_that_has_a_stamp(repo, project):
    nid = repo.create(project, 'T', 'b')
    from errors import Conflict
    with pytest.raises(Conflict):
        repo.update(project, nid, 'T2', 'b2', 'stale')


ODD_STAMPS = [5, 1.5, True, None, ['2026-01-01'], {'when': 'now'}, 'not a date', '']


@pytest.mark.parametrize('stamp', ODD_STAMPS, ids=[repr(s)[:20] for s in ODD_STAMPS])
def test_a_hand_edited_timestamp_of_any_type_never_breaks_listing_or_sorting(repo, project, stamp):
    repo.create(project, 'Normal one', 'b')
    repo.create(project, 'Normal two', 'b')
    write(project, CID, format_note(dict(title='Odd stamp', created=stamp, updated=stamp), 'body').encode())
    titles = [n['title'] for n in repo.list(project)]
    assert sorted(titles) == ['Normal one', 'Normal two', 'Odd stamp']
    assert titles[:2] == ['Normal two', 'Normal one']                        # real stamps first, newest first


@pytest.mark.parametrize('stamp', [5, 1.5, ['x'], {'a': 1}])
def test_a_note_with_a_non_text_timestamp_can_be_opened_and_saved(repo, project, stamp):
    write(project, CID, format_note(dict(title='Odd', created=stamp, updated=stamp), 'body').encode())
    note = repo.read(project, CID)
    assert note['updated'] == '' and note['created'] == ''
    repo.update(project, CID, 'Fixed', 'body', note['updated'])             # the version the edit form sends back
    healed = repo.read(project, CID)
    assert healed['title'] == 'Fixed' and isinstance(healed['updated'], str) and healed['updated']


# ---- the pages ---------------------------------------------------------------------------------------------------

@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(tmp_path, background_sync=False), tracker=FakeTracker())
    app.testing = True
    return app.test_client()


@pytest.fixture
def pid(client):
    return client.post('/new', data={'name': 'Acme'}).location.rsplit('/', 1)[-1]


@pytest.fixture
def notes_dir(client, pid):
    return next(client.application.config['CHARTER'].data_dir.glob(f'{pid}/notes'))


def test_the_notes_tab_survives_every_kind_of_damage(client, pid, notes_dir):
    client.post(f'/p/{pid}/note', data=dict(title='A fine note', body='**kept**'))
    for n, damage in enumerate(DAMAGED.values()):
        (notes_dir / f'{n:032x}.md').write_bytes(damage)
    page = client.get(f'/p/{pid}')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'A fine note' in html and '<strong>kept</strong>' in html
    assert html.count('Unreadable note') == len(DAMAGED) and html.count('class="unreadable"') == len(DAMAGED)
    assert re.search(rf'Notes <b class="count">{1 + len(DAMAGED)}</b>', html)


def test_an_unreadable_note_names_its_file_and_has_no_edit_link(client, pid, notes_dir):
    (notes_dir / f'{CID}.md').write_bytes(DAMAGED['garbage'])
    html = client.get(f'/p/{pid}').get_data(as_text=True)
    assert f'<code>{CID}.md</code>' in html and 'Repair or remove it there' in html
    assert f'/note/{CID}' not in html


def test_opening_a_damaged_note_by_url_shows_a_message_with_the_right_status(client, pid, notes_dir):
    (notes_dir / f'{CID}.md').write_bytes(DAMAGED['garbage'])
    response = client.get(f'/p/{pid}/note/{CID}')
    html = response.get_data(as_text=True)
    assert response.status_code == 500 and f'{CID}.md could not be read' in html
    assert 'Traceback' not in html and response.headers['X-Frame-Options'] == 'DENY'
    saved = client.post(f'/p/{pid}/note/{CID}', data=dict(title='T', body='b', version='x'))
    assert saved.status_code == 500 and (notes_dir / f'{CID}.md').read_bytes() == DAMAGED['garbage']


def test_a_note_without_timestamps_renders_and_can_be_edited_and_saved(client, pid, notes_dir):
    (notes_dir / f'{CID}.md').write_bytes(format_note(dict(title='Stampless'), 'hello').encode())
    page = client.get(f'/p/{pid}')
    assert page.status_code == 200 and 'Stampless' in page.get_data(as_text=True)
    edit = client.get(f'/p/{pid}/note/{CID}')
    assert edit.status_code == 200 and 'Stampless' in edit.get_data(as_text=True)
    response = client.post(f'/p/{pid}/note/{CID}', data=dict(title='Stamped now', body='hello', version=''))
    assert response.status_code == 302
    assert 'Stamped now' in client.get(f'/p/{pid}').get_data(as_text=True)
    assert re.search(r'Updated \w{3} \d\d, \d{4}', client.get(f'/p/{pid}').get_data(as_text=True))


def test_the_notes_tab_and_edit_form_survive_non_text_timestamps(client, pid, notes_dir):
    client.post(f'/p/{pid}/note', data=dict(title='Normal', body='b'))
    (notes_dir / f'{CID}.md').write_bytes(format_note(dict(title='Odd', created=5, updated=['x']), 'hello').encode())
    assert client.get(f'/p/{pid}').status_code == 200
    edit = client.get(f'/p/{pid}/note/{CID}')
    assert edit.status_code == 200 and 'Odd' in edit.get_data(as_text=True)
    saved = client.post(f'/p/{pid}/note/{CID}', data=dict(title='Fixed', body='hello', version=''))
    assert saved.status_code == 302 and 'Fixed' in client.get(f'/p/{pid}').get_data(as_text=True)


def test_the_date_filter_never_raises(client, pid, notes_dir):
    (notes_dir / f'{CID}.md').write_bytes(format_note(dict(title='Odd', created='yesterday', updated=5), 'b').encode())
    assert client.get(f'/p/{pid}').status_code == 200


def test_other_tabs_and_the_delete_page_are_unaffected_by_a_damaged_note(client, pid, notes_dir):
    (notes_dir / f'{CID}.md').write_bytes(DAMAGED['garbage'])
    for tab in ('documents', 'tasks', 'engagements'):
        assert client.get(f'/p/{pid}', query_string=dict(tab=tab)).status_code == 200
    page = client.get(f'/p/{pid}/delete').get_data(as_text=True)
    assert '1 note<' in page
    assert client.post(f'/p/{pid}/delete').status_code == 302
