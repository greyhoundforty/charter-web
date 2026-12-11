import json

import pytest

from errors import Conflict, NotFound, ValidationError
from notes import (
    NoteRepo,
    clean_source,
    draft_from_chat,
    format_note,
    parse_note,
    read_note,
    title_from_question,
    transcript,
)

CID = 'a' * 32
OTHER = 'b' * 32


@pytest.fixture
def project(tmp_path):
    (tmp_path / 'notes').mkdir()
    return tmp_path


@pytest.fixture
def repo():
    return NoteRepo()


def turn(question, reply=None, error=None, asked='2026-01-02T03:04:05+00:00', finished='2026-01-02T03:04:35+00:00'):
    t = dict(question=question, asked=asked)
    if reply is not None:
        t.update(reply=reply, finished=finished)
    if error:
        t['error'] = error
    return t


# ---- the file format -----------------------------------------------------------------------------------

def test_format_and_parse_round_trip():
    meta = dict(title='T', created='c', updated='u', source=dict(conversation=CID, turn=0), extra=[1, 'x'])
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


# ---- NoteRepo ----------------------------------------------------------------------------------------------

def test_create_read_list(repo, project):
    first = repo.create(project, '  First  ', 'a\r\nb')
    second = repo.create(project, 'Second', 'x', source=dict(conversation=CID, turn=2))
    note = repo.read(project, first)
    assert note['title'] == 'First' and note['body'] == 'a\nb' and note['id'] == first and 'source' not in note
    assert repo.read(project, second)['source'] == dict(conversation=CID, turn=2)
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


def test_update_keeps_the_source_and_any_other_header_fields(repo, project):
    nid = repo.create(project, 'T', 'b', source=dict(conversation=CID, turn=1))
    file = project / 'notes' / f'{nid}.md'
    meta, body = parse_note(file.read_text())
    file.write_text(format_note({**meta, 'owner': 'someone', 'labels': ['x']}, body))
    repo.update(project, nid, 'T2', 'b2', repo.read(project, nid)['updated'])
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


# ---- source handling -------------------------------------------------------------------------------------

@pytest.mark.parametrize('value, expected', [
    (dict(conversation=CID), dict(conversation=CID)),
    (dict(conversation=CID, turn=None), dict(conversation=CID)),
    (dict(conversation=CID, turn=0), dict(conversation=CID, turn=0)),
    (dict(conversation=CID, turn=7, junk='x'), dict(conversation=CID, turn=7)),
    (None, None), ('text', None), ([], None), ({}, None),
    (dict(conversation=5), None), (dict(conversation='nothex'), None), (dict(conversation='../' + 'a' * 29), None),
    (dict(conversation=CID, turn='1'), None), (dict(conversation=CID, turn=-1), None),
    (dict(conversation=CID, turn=True), None), (dict(conversation=CID, turn=1.5), None),
])
def test_clean_source(value, expected):
    assert clean_source(value) == expected


def test_a_hand_edited_bad_source_is_dropped_on_read_and_on_update(repo, project):
    nid = repo.create(project, 'T', 'b')
    file = project / 'notes' / f'{nid}.md'
    meta, body = parse_note(file.read_text())
    file.write_text(format_note({**meta, 'source': dict(conversation='../../etc', turn='x')}, body))
    assert 'source' not in repo.read(project, nid)
    repo.update(project, nid, 'T', 'b', meta['updated'])
    assert 'source' not in parse_note(file.read_text())[0]


def test_sources_groups_notes_by_turn(repo, project):
    a = repo.create(project, 'A', 'x', source=dict(conversation=CID, turn=0))
    b = repo.create(project, 'B', 'x', source=dict(conversation=CID, turn=0))
    c = repo.create(project, 'C', 'x', source=dict(conversation=CID))
    repo.create(project, 'D', 'x', source=dict(conversation=OTHER, turn=0))
    repo.create(project, 'E', 'x')
    found = repo.sources(project, CID)
    assert set(found) == {0, None}
    assert sorted(n['id'] for n in found[0]) == sorted([a, b]) and [n['id'] for n in found[None]] == [c]
    assert found[0][0].keys() == {'id', 'title'}
    assert repo.sources(project, 'c' * 32) == {}


# ---- drafts from chats ----------------------------------------------------------------------------------------

@pytest.mark.parametrize('question, expected', [
    ('What is PowerVS?', 'What is PowerVS?'),
    ('\n\n  spaced   out\t line  \nsecond line', 'spaced out line'),
    ('', 'Bob chat'), ('   \n \n', 'Bob chat'), (None, 'Bob chat'),
    ('x' * 100, 'x' * 100),
])
def test_title_from_question(question, expected):
    assert title_from_question(question) == expected


def test_long_titles_are_cut_with_an_ellipsis_within_the_limit():
    title = title_from_question('word ' * 60)
    assert len(title) <= 100 and title.endswith('…') and '  ' not in title
    assert len(title_from_question('y' * 500)) == 100


def test_transcript_quotes_questions_and_skips_turns_without_replies():
    chat = dict(turns=[turn('First\n\nsecond para', 'Answer **one**'), turn('Lost', error='Bob is away'),
                       turn('Third', 'Answer two', asked='2026-01-02T04:00:00+00:00',
                            finished='2026-01-02T04:00:09+00:00')])
    text = transcript(chat)
    assert '> First\n>\n> second para' in text and 'Answer **one**' in text and 'Answer two' in text
    assert 'Lost' not in text and 'Bob is away' not in text
    assert text.count('**You**') == 2 and text.count('**Bob**') == 2 and text.count('\n---\n') == 1
    assert 'Jan 02, 2026 · 03:04:05 UTC' in text and 'Jan 02, 2026 · 04:00:09 UTC' in text


def test_transcript_without_any_reply_is_empty():
    assert transcript(dict(turns=[turn('Q', error='x'), turn('Q2')])) == ''


def test_draft_for_one_reply_uses_that_turns_question_and_reply():
    chat = dict(turns=[turn('First question', 'First answer\n'), turn('Second question\nmore', '  Second answer  ')])
    draft = draft_from_chat(chat, CID, '1')
    assert draft == dict(title='Second question', body='Second answer', source=dict(conversation=CID, turn=1),
                         kind='reply')
    assert draft_from_chat(chat, CID, 0)['body'] == 'First answer'


def test_draft_for_the_whole_conversation():
    chat = dict(turns=[turn('First question', 'A1'), turn('Second', 'A2')])
    draft = draft_from_chat(chat, CID)
    assert draft['title'] == 'First question' and draft['kind'] == 'conversation'
    assert draft['source'] == dict(conversation=CID)
    assert 'A1' in draft['body'] and 'A2' in draft['body']


@pytest.mark.parametrize('bad', ['2', '-1', 'x', '', '1.5', ' 1', '1 ', '²', '٣', '99', '0x1'])
def test_bad_turns_are_not_found(bad):
    chat = dict(turns=[turn('Q', 'A'), turn('Q2', 'A2')])
    with pytest.raises(NotFound):
        draft_from_chat(chat, CID, bad)


def test_turns_without_a_reply_and_empty_chats_are_not_found():
    chat = dict(turns=[turn('Q', 'A'), turn('Q2', error='boom'), turn('Q3')])
    for index in (1, 2):
        with pytest.raises(NotFound):
            draft_from_chat(chat, CID, index)
    for chat in (dict(turns=[]), dict(turns=[turn('Q', error='x')])):
        with pytest.raises(NotFound):
            draft_from_chat(chat, CID)


def test_notes_are_plain_json_headers_other_tools_can_read(repo, project):
    nid = repo.create(project, 'T', 'body', source=dict(conversation=CID, turn=0))
    first_line = (project / 'notes' / f'{nid}.md').read_text().split('\n', 1)[0]
    assert json.loads(first_line.removeprefix('<!-- ').removesuffix(' -->'))['source'] == dict(conversation=CID, turn=0)
    assert read_note(project / 'notes' / f'{nid}.md')['title'] == 'T'


# ---- hardening ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('bad', ['9' * 5000, '9' * 40, '00', '01', '007', '0' * 5000])
def test_huge_or_non_canonical_turns_are_not_found_without_errors(bad):
    chat = dict(turns=[turn('Q', 'A')] * 12)
    with pytest.raises(NotFound):
        draft_from_chat(chat, CID, bad)


def test_the_last_valid_turn_index_is_accepted_and_one_past_it_is_not():
    chat = dict(turns=[turn(f'Q{i}', f'A{i}') for i in range(12)])
    assert draft_from_chat(chat, CID, '11')['body'] == 'A11' and draft_from_chat(chat, CID, '0')['body'] == 'A0'
    with pytest.raises(NotFound):
        draft_from_chat(chat, CID, '12')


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


def test_sources_ignores_unreadable_notes_and_still_finds_the_good_ones(repo, project, caplog):
    good = repo.create(project, 'Good', 'b', source=dict(conversation=CID, turn=0))
    notes = project / 'notes'
    (notes / f'{"1" * 32}.md').write_text('not a note at all')
    (notes / f'{"2" * 32}.md').write_text('')
    (notes / f'{"3" * 32}.md').write_text('<!-- [1, 2, 3] -->\n\nlist header')
    (notes / f'{"4" * 32}.md').write_text('<!-- {"source": {"conversation": "%s"}} -->\n\nno title' % CID)
    (notes / f'{"5" * 32}.md').write_bytes(b'\xff\xfe\x00 garbage \xc3\x28')
    (notes / f'{"6" * 32}.md').write_text('<!-- {"title": "Huge", "n": ' + '9' * 5000 + '} -->\n\nbody')
    with caplog.at_level('WARNING', logger='charter.notes'):
        found = repo.sources(project, CID)
    assert [n['id'] for n in found[0]] == [good] and list(found) == [0]
    assert 'Skipping unreadable note' in caplog.text


def test_sources_is_newest_first_and_reads_only_the_header(repo, project):
    first = repo.create(project, 'First', 'x', source=dict(conversation=CID, turn=0))
    second = repo.create(project, 'Second', 'x', source=dict(conversation=CID, turn=0))
    file = project / 'notes' / f'{first}.md'
    file.write_bytes(file.read_bytes() + b'\n\n\xff\xff body with invalid utf-8 ' + b'x' * 200_000)
    assert [n['id'] for n in repo.sources(project, CID)[0]] == [second, first]
