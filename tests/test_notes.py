import json

import pytest

from errors import Conflict, NotFound, ValidationError
from notes import NoteRepo, format_note, parse_note, read_note

CID = 'a' * 32


@pytest.fixture
def project(tmp_path):
    (tmp_path / 'notes').mkdir()
    return tmp_path


@pytest.fixture
def repo():
    return NoteRepo()


# ---- the file format -----------------------------------------------------------------------------------

def test_format_and_parse_round_trip():
    meta = dict(title='T', created='c', updated='u', extra=[1, 'x'])
    assert parse_note(format_note(meta, 'line one\n\nline two')) == (meta, 'line one\n\nline two')


@pytest.mark.parametrize('title', ['a --> b', '--> start', 'end -->', '<!-- nested -->', 'x-->y-->z', 'café → ok'])
def test_header_is_always_one_well_formed_comment(title):
    text = format_note(dict(title=title, updated='u'), 'body')
    header = text.split('\n\n', 1)[0]
    assert header.startswith('<!-- ') and header.endswith(' -->') and header.count('-->') == 1
    assert parse_note(text)[0]['title'] == title


def test_notes_written_before_this_change_still_parse():
    stamp = '2026-01-01T00:00:00+00:00'
    old = '<!-- {"title": "Kickoff", "created": "%s", "updated": "%s"} -->\n\nHi' % (stamp, stamp)
    meta, body = parse_note(old)
    assert meta['title'] == 'Kickoff' and body == 'Hi'


def test_notes_are_plain_json_headers_other_tools_can_read(repo, project):
    nid = repo.create(project, 'T', 'body')
    first_line = (project / 'notes' / f'{nid}.md').read_text().split('\n', 1)[0]
    assert json.loads(first_line.removeprefix('<!-- ').removesuffix(' -->'))['title'] == 'T'
    assert read_note(project / 'notes' / f'{nid}.md')['title'] == 'T'


# ---- NoteRepo ----------------------------------------------------------------------------------------------

def test_create_read_list(repo, project):
    first = repo.create(project, '  First  ', 'a\r\nb')
    second = repo.create(project, 'Second', 'x')
    note = repo.read(project, first)
    assert note['title'] == 'First' and note['body'] == 'a\nb' and note['id'] == first
    assert [n['id'] for n in repo.list(project)] == [second, first]          # newest first


@pytest.mark.parametrize('title', ['', '   ', None, 'x' * 201])
def test_titles_are_validated_with_the_old_message(repo, project, title):
    with pytest.raises(ValidationError, match='Enter a title between 1 and 200 characters.'):
        repo.create(project, title, 'b')
    assert list((project / 'notes').iterdir()) == []


def test_update_changes_title_body_and_updated_only(repo, project):
    nid = repo.create(project, 'Old', 'old body')
    before = repo.read(project, nid)
    repo.update(project, nid, 'New', 'new body', before['updated'])
    after = repo.read(project, nid)
    assert (after['title'], after['body'], after['created']) == ('New', 'new body', before['created'])
    assert after['updated'] > before['updated']


def test_update_keeps_other_header_fields_such_as_a_source_left_by_an_older_version(repo, project):
    nid = repo.create(project, 'T', 'b')
    file = project / 'notes' / f'{nid}.md'
    meta, body = parse_note(file.read_text())
    legacy = {**meta, 'source': dict(conversation=CID, turn=1), 'owner': 'someone', 'labels': ['x']}
    file.write_text(format_note(legacy, body))
    repo.update(project, nid, 'T2', 'b2', meta['updated'])
    saved, _ = parse_note(file.read_text())
    assert saved['source'] == dict(conversation=CID, turn=1)
    assert (saved['owner'], saved['labels'], saved['title']) == ('someone', ['x'], 'T2')


@pytest.mark.parametrize('version', [None, '', 'stale'])
def test_update_with_a_stale_version_conflicts_and_changes_nothing(repo, project, version):
    nid = repo.create(project, 'T', 'b')
    file = project / 'notes' / f'{nid}.md'
    before = file.read_text()
    with pytest.raises(Conflict, match='changed while you were editing'):
        repo.update(project, nid, 'T2', 'b2', version)
    assert file.read_text() == before


def test_update_checks_the_version_before_the_title(repo, project):
    nid = repo.create(project, 'T', 'b')
    with pytest.raises(Conflict):
        repo.update(project, nid, '', 'b', 'stale')


@pytest.mark.parametrize('nid', ['nothex', 'A' * 32, '../' + 'a' * 29, CID])
def test_unknown_or_invalid_ids_are_not_found(repo, project, nid):
    with pytest.raises(NotFound):
        repo.read(project, nid)
    with pytest.raises(NotFound):
        repo.update(project, nid, 't', 'b', 'v')


def test_symlinked_notes_are_not_followed(repo, project, tmp_path_factory):
    outside = tmp_path_factory.mktemp('outside') / 'n.md'
    outside.write_text(format_note(dict(title='Outside', updated='u'), 'secret'))
    (project / 'notes' / f'{CID}.md').symlink_to(outside)
    with pytest.raises(NotFound):
        repo.read(project, CID)
    assert repo.list(project) == []


def test_header_keys_named_id_or_body_cannot_break_reading(repo, project):
    file = project / 'notes' / f'{CID}.md'
    file.write_text(format_note(dict(title='T', updated='u', id='evil', body='evil'), 'real body'))
    note = read_note(file)
    assert note['id'] == CID and note['body'] == 'real body'
    assert [n['id'] for n in repo.list(project)] == [CID]
    repo.update(project, CID, 'T2', 'new', 'u')
    meta, _ = parse_note(file.read_text())
    assert 'id' not in meta and 'body' not in meta and meta['title'] == 'T2'


def test_listing_survives_a_note_without_an_updated_stamp(repo, project):
    (project / 'notes' / f'{CID}.md').write_text(format_note(dict(title='No stamp'), 'b'))
    newer = repo.create(project, 'Newer', 'b')
    assert [n['id'] for n in repo.list(project)] == [newer, CID]
