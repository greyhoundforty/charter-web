import json
import re

import pytest
from fakes import FakeAssistant, FakeTracker

from app import Settings, create_app
from errors import AssistantError
from notes import format_note, parse_note

CID = 'a' * 32
SECOND = 'b' * 32


@pytest.fixture
def assistant():
    return FakeAssistant()


@pytest.fixture
def app(tmp_path, assistant):
    app = create_app(Settings(tmp_path, background_sync=False), tracker=FakeTracker(), assistant=assistant)
    app.testing = True
    return app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def pid(client):
    return client.post('/new', data={'name': 'Acme'}).location.rsplit('/', 1)[-1]


@pytest.fixture
def notes_dir(app, pid):
    return app.config['CHARTER'].data_dir / pid / 'notes'


def ask(client, pid, question, version, cid=CID):
    data = dict(question=question, version=str(version))
    assert client.post(f'/p/{pid}/conversations/{cid}', data=data).status_code == 302


def say(assistant, text):
    assistant.text = text


def inputs(page):
    """The note form's field values, from the rendered page."""
    value = lambda name: re.search(rf'name="{name}" value="([^"]*)"', page)         # noqa: E731
    body = re.search(r'<textarea[^>]*name="body">(.*?)</textarea>', page, re.S)
    return dict(title=value('title').group(1), body=body.group(1) if body else None,
                conversation=(value('source_conversation') or [None, None])[1],
                turn=(value('source_turn') or [None, None])[1])


def saved_notes(notes_dir):
    return sorted(notes_dir.glob('*.md'))


@pytest.fixture
def chat(client, pid, assistant):
    say(assistant, 'First answer\n\n| a | b |\n|---|---|\n| 1 | 2 |')
    ask(client, pid, 'What is PowerVS?\nSecond line of the question', 0)
    say(assistant, 'Second answer')
    ask(client, pid, 'And pricing?', 1)
    return CID


# ---- saving one reply --------------------

def test_the_prefilled_editor_shows_title_and_reply_and_writes_nothing(client, pid, chat, notes_dir):
    response = client.get(f'/p/{pid}/note', query_string=dict(chat=chat, turn=0))
    page = response.get_data(as_text=True)
    assert response.status_code == 200 and 'Save Bob reply as note' in page and 'Edit it below before saving' in page
    form = inputs(page)
    assert form['title'] == 'What is PowerVS?' and form['body'].startswith('First answer')
    assert (form['conversation'], form['turn']) == (CID, '0')
    assert saved_notes(notes_dir) == []                                  # opening the editor saves nothing


def test_saving_the_draft_creates_a_note_with_a_source_and_shows_a_link_back(client, pid, chat, notes_dir):
    form = inputs(client.get(f'/p/{pid}/note', query_string=dict(chat=chat, turn=1)).get_data(as_text=True))
    data = dict(title=form['title'], body=form['body'], source_conversation=form['conversation'],
                source_turn=form['turn'])
    response = client.post(f'/p/{pid}/note', data=data)
    assert response.status_code == 302
    [file] = saved_notes(notes_dir)
    meta, body = parse_note(file.read_text())
    assert meta['title'] == 'And pricing?' and body == 'Second answer'
    assert meta['source'] == dict(conversation=CID, turn=1)
    project_page = client.get(f'/p/{pid}').get_data(as_text=True)
    assert 'Second answer' in project_page and 'From Bob chat' in project_page
    assert f'/p/{pid}/conversations/{CID}' in project_page
    note_page = client.get(f'/p/{pid}/note/{file.stem}').get_data(as_text=True)
    assert 'From Bob chat' in note_page and 'What is PowerVS?' in note_page and 'reply 2' in note_page


def test_the_user_can_edit_before_saving_and_what_they_typed_is_what_is_stored(client, pid, chat, notes_dir):
    client.post(f'/p/{pid}/note', data=dict(title='My own title', body='Trimmed to the useful part',
                                           source_conversation=chat, source_turn='0'))
    meta, body = parse_note(saved_notes(notes_dir)[0].read_text())
    assert (meta['title'], body) == ('My own title', 'Trimmed to the useful part')
    assert meta['source']['turn'] == 0


def test_editing_a_saved_note_keeps_its_source(client, pid, chat, notes_dir):
    client.post(f'/p/{pid}/note', data=dict(title='T', body='b', source_conversation=chat, source_turn='0'))
    [file] = saved_notes(notes_dir)
    version = parse_note(file.read_text())[0]['updated']
    edit = dict(title='Renamed', body='new', version=version)
    assert client.post(f'/p/{pid}/note/{file.stem}', data=edit).status_code == 302
    meta, body = parse_note(file.read_text())
    assert (meta['title'], body) == ('Renamed', 'new') and meta['source'] == dict(conversation=CID, turn=0)
    assert 'From Bob chat' in client.get(f'/p/{pid}').get_data(as_text=True)


def test_the_same_reply_can_be_saved_twice_and_both_are_marked(client, pid, chat, notes_dir):
    for title in ('Excerpt one', 'Excerpt two'):
        client.post(f'/p/{pid}/note', data=dict(title=title, body='x', source_conversation=chat, source_turn='0'))
    page = client.get(f'/p/{pid}/conversations/{chat}').get_data(as_text=True)
    assert 'Excerpt one' in page and 'Excerpt two' in page and len(saved_notes(notes_dir)) == 2


# ---- saving the whole conversation --------------------

def test_whole_conversation_draft_is_a_transcript_of_the_replies(client, pid, chat):
    page = client.get(f'/p/{pid}/note', query_string=dict(chat=chat)).get_data(as_text=True)
    assert 'Save conversation as note' in page
    form = inputs(page)
    assert form['title'] == 'What is PowerVS?' and (form['conversation'], form['turn']) == (CID, '')
    assert '&gt; What is PowerVS?' in form['body']
    assert 'First answer' in form['body'] and 'Second answer' in form['body']
    assert form['body'].count('**You**') == 2 and '---' in form['body']


def test_saving_the_conversation_stores_a_source_without_a_turn(client, pid, chat, notes_dir):
    form = inputs(client.get(f'/p/{pid}/note', query_string=dict(chat=chat)).get_data(as_text=True))
    client.post(f'/p/{pid}/note', data=dict(title=form['title'], body='the transcript', source_conversation=chat,
                                           source_turn=form['turn']))
    [file] = saved_notes(notes_dir)
    assert parse_note(file.read_text())[0]['source'] == dict(conversation=CID)
    assert 'whole conversation' in client.get(f'/p/{pid}/note/{file.stem}').get_data(as_text=True)


def test_turns_that_failed_are_left_out_of_the_transcript(client, pid, assistant, chat):
    assistant.error = AssistantError('Bob is away')
    ask(client, pid, 'This one failed', 2)
    form = inputs(client.get(f'/p/{pid}/note', query_string=dict(chat=chat)).get_data(as_text=True))
    assert 'This one failed' not in form['body'] and 'Bob is away' not in form['body']


# ---- the conversation page --------------------

def test_conversation_offers_save_links_only_for_replies(client, pid, assistant, chat):
    assistant.error = AssistantError('Bob is away')
    ask(client, pid, 'This one failed', 2)
    page = client.get(f'/p/{pid}/conversations/{chat}').get_data(as_text=True)
    assert page.count('Save as note') == 2 and 'Save conversation as note' in page
    assert f'chat={chat}&amp;turn=0' in page and f'chat={chat}&amp;turn=1' in page and 'turn=2' not in page


def test_conversations_without_a_reply_offer_no_save_links(client, pid, assistant):
    assistant.error = AssistantError('Bob is away')
    ask(client, pid, 'Only failures here', 0)
    page = client.get(f'/p/{pid}/conversations/{CID}').get_data(as_text=True)
    assert 'Save as note' not in page and 'Save conversation as note' not in page


def test_saved_notes_are_marked_on_the_reply_and_the_conversation_they_came_from(client, pid, chat):
    before = client.get(f'/p/{pid}/conversations/{chat}').get_data(as_text=True)
    assert 'Saved as' not in before
    client.post(f'/p/{pid}/note', data=dict(title='Reply note', body='x', source_conversation=chat, source_turn='1'))
    client.post(f'/p/{pid}/note', data=dict(title='Whole note', body='x', source_conversation=chat, source_turn=''))
    page = client.get(f'/p/{pid}/conversations/{chat}').get_data(as_text=True)
    assert page.count('Saved as') == 2 and 'Reply note' in page and 'Whole note' in page
    first_reply_block = page.split('Second answer')[0]
    assert 'Reply note' not in first_reply_block                        # the marker is on turn 1, not turn 0


def test_markers_do_not_cross_conversations(client, pid, assistant, chat):
    say(assistant, 'Other answer')
    ask(client, pid, 'A different chat', 0, cid=SECOND)
    client.post(f'/p/{pid}/note', data=dict(title='From first', body='x', source_conversation=chat, source_turn='0'))
    assert 'From first' not in client.get(f'/p/{pid}/conversations/{SECOND}').get_data(as_text=True)


# ---- bad input --------------------

@pytest.mark.parametrize('query', [
    dict(chat='nothex'), dict(chat='b' * 32), dict(chat=CID, turn='99'), dict(chat=CID, turn='-1'),
    dict(chat=CID, turn='x'), dict(chat=CID, turn='1.5'), dict(chat=CID, turn='²'),
])
def test_bad_prefill_requests_are_not_found(client, pid, chat, query):
    assert client.get(f'/p/{pid}/note', query_string=query).status_code == 404


def test_failed_turns_cannot_be_prefilled(client, pid, assistant, chat):
    assistant.error = AssistantError('Bob is away')
    ask(client, pid, 'Failed', 2)
    assert client.get(f'/p/{pid}/note', query_string=dict(chat=chat, turn='2')).status_code == 404


def test_an_empty_turn_means_the_whole_conversation(client, pid, chat):
    page = client.get(f'/p/{pid}/note', query_string=dict(chat=chat, turn='')).get_data(as_text=True)
    assert 'Save conversation as note' in page


def test_the_chat_parameter_is_ignored_when_editing_an_existing_note(client, pid, chat, notes_dir):
    client.post(f'/p/{pid}/note', data=dict(title='Existing', body='b'))
    [file] = saved_notes(notes_dir)
    page = client.get(f'/p/{pid}/note/{file.stem}', query_string=dict(chat=chat, turn='0')).get_data(as_text=True)
    assert 'Edit note' in page and inputs(page)['title'] == 'Existing' and 'source_conversation' not in page


@pytest.mark.parametrize('fields', [
    dict(source_conversation='b' * 32, source_turn='0'),                 # no such conversation
    dict(source_conversation=CID, source_turn='99'),                     # no such turn
    dict(source_conversation=CID, source_turn='abc'),
    dict(source_conversation='../' + 'a' * 29, source_turn='0'),
    dict(source_conversation='nothex'),
])
def test_forged_source_fields_are_rejected_and_nothing_is_saved(client, pid, chat, notes_dir, fields):
    response = client.post(f'/p/{pid}/note', data=dict(title='Forged', body='x', **fields))
    assert response.status_code == 400 and 'no longer exists' in response.get_data(as_text=True)
    assert saved_notes(notes_dir) == []


def test_a_forged_source_for_a_failed_turn_is_rejected(client, pid, assistant, chat, notes_dir):
    assistant.error = AssistantError('Bob is away')
    ask(client, pid, 'Failed', 2)
    assert client.post(f'/p/{pid}/note', data=dict(title='F', body='x', source_conversation=chat,
                                                    source_turn='2')).status_code == 400
    assert saved_notes(notes_dir) == []


def test_a_stray_turn_without_a_conversation_just_makes_a_plain_note(client, pid, notes_dir):
    client.post(f'/p/{pid}/note', data=dict(title='Plain', body='x', source_turn='3'))
    assert 'source' not in parse_note(saved_notes(notes_dir)[0].read_text())[0]


def test_a_source_field_cannot_be_smuggled_in_when_editing(client, pid, chat, notes_dir):
    client.post(f'/p/{pid}/note', data=dict(title='Plain', body='x'))
    [file] = saved_notes(notes_dir)
    version = parse_note(file.read_text())[0]['updated']
    client.post(f'/p/{pid}/note/{file.stem}', data=dict(title='T', body='x', version=version,
                                                         source_conversation=chat, source_turn='0'))
    assert 'source' not in parse_note(file.read_text())[0]


# ---- robustness --------------------

def test_a_hand_edited_source_never_breaks_the_pages(client, pid, notes_dir):
    client.post(f'/p/{pid}/note', data=dict(title='Hand edited', body='b'))
    [file] = saved_notes(notes_dir)
    meta, body = parse_note(file.read_text())
    hostile = (dict(conversation='../../x'), dict(conversation=CID, turn='1'), 'nonsense', 42, dict(conversation=None))
    for bad in hostile:
        file.write_text(format_note({**meta, 'source': bad}, body))
        assert client.get(f'/p/{pid}').status_code == 200
        assert 'From Bob chat' not in client.get(f'/p/{pid}').get_data(as_text=True)
        assert client.get(f'/p/{pid}/note/{file.stem}').status_code == 200


def test_a_source_pointing_at_a_missing_conversation_shows_no_banner(client, pid, notes_dir):
    client.post(f'/p/{pid}/note', data=dict(title='Orphan', body='b'))
    [file] = saved_notes(notes_dir)
    meta, body = parse_note(file.read_text())
    file.write_text(format_note({**meta, 'source': dict(conversation=SECOND)}, body))
    page = client.get(f'/p/{pid}/note/{file.stem}')
    assert page.status_code == 200 and 'From Bob chat' not in page.get_data(as_text=True)


def test_hostile_questions_and_replies_are_escaped_and_cannot_break_the_header(client, pid, assistant, notes_dir):
    say(assistant, '<script>alert(1)</script> and --> and <!-- inside the reply')
    ask(client, pid, '<img src=x onerror=alert(1)> --> why?', 0)
    page = client.get(f'/p/{pid}/note', query_string=dict(chat=CID, turn='0')).get_data(as_text=True)
    assert '<script>' not in page and '<img src=x' not in page and '&lt;script&gt;' in page
    form = inputs(page)
    client.post(f'/p/{pid}/note', data=dict(title=form['title'].replace('&lt;', '<').replace('&gt;', '>'),
                                           body='<script>alert(1)</script> --> end', source_conversation=CID,
                                           source_turn='0'))
    [file] = saved_notes(notes_dir)
    header = file.read_text().split('\n\n', 1)[0]
    assert header.count('-->') == 1 and parse_note(file.read_text())[0]['source']['turn'] == 0
    shown = client.get(f'/p/{pid}').get_data(as_text=True)
    assert '<script>alert(1)</script>' not in shown and '<img src=x' not in shown


def test_saving_notes_does_not_change_the_conversation(client, pid, chat, app):
    chat_file = app.config['CHARTER'].data_dir / pid / 'conversations' / f'{chat}.json'
    before = chat_file.read_text()
    client.post(f'/p/{pid}/note', data=dict(title='T', body='b', source_conversation=chat, source_turn='0'))
    assert chat_file.read_text() == before and json.loads(before)['turns'][0]['reply'].startswith('First answer')


# ---- review findings ---------------------------------------------------------------------------------------------

def test_a_huge_turn_number_is_a_404_not_a_500(client, pid, chat):
    assert client.get(f'/p/{pid}/note', query_string=dict(chat=chat, turn='9' * 5000)).status_code == 404
    assert client.get(f'/p/{pid}/note', query_string=dict(chat=chat, turn='01')).status_code == 404


def test_a_forged_huge_source_turn_is_rejected_not_a_500(client, pid, chat, notes_dir):
    response = client.post(f'/p/{pid}/note', data=dict(title='T', body='x', source_conversation=chat,
                                                        source_turn='9' * 5000))
    assert response.status_code == 400 and saved_notes(notes_dir) == []


def test_one_broken_note_never_breaks_the_conversation_or_project_pages(client, pid, chat, notes_dir):
    client.post(f'/p/{pid}/note', data=dict(title='Good one', body='b', source_conversation=chat, source_turn='0'))
    (notes_dir / f'{"1" * 32}.md').write_text('garbage')
    (notes_dir / f'{"2" * 32}.md').write_text(format_note(dict(title='No stamp'), 'b'))
    (notes_dir / f'{"3" * 32}.md').write_text(format_note(dict(title='Odd keys', updated='u', id='x', body='y'), 'b'))
    page = client.get(f'/p/{pid}/conversations/{chat}')
    assert page.status_code == 200 and 'Good one' in page.get_data(as_text=True)


def test_the_title_is_checked_before_the_source(client, pid, chat, notes_dir):
    response = client.post(f'/p/{pid}/note', data=dict(title='  ', body='x', source_conversation='b' * 32,
                                                        source_turn='0'))
    assert response.status_code == 400 and 'Enter a title' in response.get_data(as_text=True)
    assert 'no longer exists' not in response.get_data(as_text=True)


def test_the_notes_list_links_only_to_conversations_that_exist(client, pid, chat, notes_dir, app):
    client.post(f'/p/{pid}/note', data=dict(title='Linked', body='b', source_conversation=chat, source_turn='0'))
    assert 'From Bob chat' in client.get(f'/p/{pid}').get_data(as_text=True)
    (app.config['CHARTER'].data_dir / pid / 'conversations' / f'{chat}.json').unlink()
    page = client.get(f'/p/{pid}')
    assert page.status_code == 200 and 'From Bob chat' not in page.get_data(as_text=True)


def test_a_corrupt_conversation_file_does_not_break_the_note_page(client, pid, chat, notes_dir, app):
    client.post(f'/p/{pid}/note', data=dict(title='Linked', body='b', source_conversation=chat, source_turn='0'))
    [file] = saved_notes(notes_dir)
    (app.config['CHARTER'].data_dir / pid / 'conversations' / f'{chat}.json').write_text('{not json')
    page = client.get(f'/p/{pid}/note/{file.stem}')
    assert page.status_code == 200 and 'From Bob chat' not in page.get_data(as_text=True)
