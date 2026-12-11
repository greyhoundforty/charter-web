import json
import threading

import pytest

from app import Settings, create_app
from chats import ChatRepo, ChatService
from errors import AssistantError, Conflict, NotFound, ValidationError

CID = 'a' * 32


class FakeAssistant:
    def __init__(self):
        self.calls = []
        self.error = None
        self.on_reply = None

    def reply(self, workspace, turns):
        self.calls.append([dict(t) for t in turns])
        if self.on_reply:
            self.on_reply()
        if self.error:
            raise self.error
        return f'answer {len(turns)}'


@pytest.fixture
def project(tmp_path):
    (tmp_path / 'proj').mkdir()
    return tmp_path / 'proj'


@pytest.fixture
def assistant():
    return FakeAssistant()


@pytest.fixture
def service(assistant):
    return ChatService(ChatRepo(), assistant)


def saved(project):
    return json.loads((project / 'conversations' / f'{CID}.json').read_text())


def test_ask_records_question_and_reply(service, project):
    chat = service.ask(project, CID, '  First?  ', '0')
    turn = saved(project)['turns'][0]
    assert chat['turns'][0]['reply'] == 'answer 1' and turn['question'] == 'First?'
    assert turn['asked'] <= turn['finished'] and saved(project)['updated'] == turn['finished']


def test_question_is_saved_before_the_assistant_runs(service, project, assistant):
    seen = []
    assistant.on_reply = lambda: seen.append(saved(project)['turns'][0].copy())
    service.ask(project, CID, 'Q', '0')
    assert seen[0]['question'] == 'Q' and 'reply' not in seen[0]


def test_assistant_failure_is_recorded_not_raised(service, project, assistant):
    assistant.error = AssistantError('Bob is away')
    service.ask(project, CID, 'Q', '0')
    turn = saved(project)['turns'][0]
    assert turn['error'] == 'Bob is away' and 'reply' not in turn and turn['finished']


def test_unexpected_assistant_crash_is_still_recorded(service, project, assistant):
    assistant.error = RuntimeError('kaboom')
    service.ask(project, CID, 'Q', '0')
    turn = saved(project)['turns'][0]
    assert 'failed unexpectedly' in turn['error'] and 'kaboom' not in turn['error'] and turn['finished']
    service.ask(project, CID, 'Q2', '1')                     # the lock was released and the chat is usable


def test_follow_up_passes_all_turns_to_the_assistant(service, project, assistant):
    service.ask(project, CID, 'one', '0')
    service.ask(project, CID, 'two', '1')
    assert [t['question'] for t in assistant.calls[1]] == ['one', 'two']


@pytest.mark.parametrize('version', [None, '', '5', '01', 'x'])
def test_stale_or_malformed_version_conflicts_and_saves_nothing(service, project, version):
    service.ask(project, CID, 'one', '0')
    with pytest.raises(Conflict, match='has changed'):
        service.ask(project, CID, 'two', version)
    assert len(saved(project)['turns']) == 1


@pytest.mark.parametrize('question', [None, '', '   ', 'x' * 12001])
def test_bad_questions_are_rejected(service, project, assistant, question):
    with pytest.raises(ValidationError, match='between 1 and 12000'):
        service.ask(project, CID, question, '0')
    assert assistant.calls == []


def test_busy_conversation_conflicts(service, project, assistant):
    entered, release = threading.Event(), threading.Event()

    def block():
        entered.set()
        release.wait(5)
    assistant.on_reply = block
    worker = threading.Thread(target=service.ask, args=(project, CID, 'slow', '0'))
    worker.start()
    try:
        assert entered.wait(5)
        with pytest.raises(Conflict, match='is answering'):
            service.ask(project, CID, 'second', '1')
    finally:
        release.set()
        worker.join(5)


@pytest.mark.parametrize('cid', ['nothex', 'A' * 32, '../' + 'a' * 29])
def test_bad_ids_are_not_found(service, project, cid):
    with pytest.raises(NotFound):
        service.ask(project, cid, 'Q', '0')


def test_symlinked_chat_and_folder_are_refused(service, project, tmp_path):
    (project / 'conversations').mkdir()
    (tmp_path / 'outside.json').write_text('{"turns": []}')
    (project / 'conversations' / f'{CID}.json').symlink_to(tmp_path / 'outside.json')
    with pytest.raises(NotFound):
        service.ask(project, CID, 'Q', '0')
    other = tmp_path / 'p2'
    other.mkdir()
    (other / 'conversations').symlink_to(tmp_path)
    with pytest.raises(ValidationError, match='inside the project'):
        service.ask(other, CID, 'Q', '0')


def test_read_missing_is_not_found(service, project):
    with pytest.raises(NotFound):
        service.repo.read(project, CID)


def test_search_matches_any_turn_and_sorts_newest_first(service, project):
    service.ask(project, CID, 'alpha topic', '0')
    service.ask(project, 'b' * 32, 'beta topic', '0')
    service.ask(project, CID, 'second turn about gamma', '1')
    found = service.repo.search(project, 'GAMMA')
    assert [(c['id'], c['title'], c['match']) for c in found] == [(CID, 'alpha topic', 'second turn about gamma')]
    assert [c['id'] for c in service.repo.search(project, '')] == [CID, 'b' * 32]


@pytest.fixture
def web(tmp_path, assistant):
    app = create_app(Settings(tmp_path, background_sync=False), tracker=object(), assistant=assistant)
    app.testing = True
    client = app.test_client()
    (tmp_path / 'p1').mkdir()
    (tmp_path / 'p1' / 'project.json').write_text('{"name": "P1", "created": "2026-01-01T00:00:00Z"}')
    (tmp_path / 'p1' / 'links.json').write_text('{}')
    return client


def test_both_entry_points_share_the_service(web, assistant):
    url = f'/p/p1/conversations/{CID}'
    assert web.post('/issues/ask-bob', data=dict(project='p1', cid=CID, question='Hi', version='0')).location == url
    assert web.post(url, data=dict(question='Again', version='1')).location == url
    page = web.get(url).get_data(as_text=True)
    assert 'answer 1' in page and 'answer 2' in page
    assert web.post(url, data=dict(question='Stale', version='1')).status_code == 409
    assert web.post(url, data=dict(question='', version='2')).status_code == 400
    assert web.get(f'/p/p1/conversations/{"c" * 32}').status_code == 404


def test_dashboard_entry_point_validates_its_form_ids(web, tmp_path):
    ok = dict(question='Hi', version='0')
    assert web.post('/issues/ask-bob', data=dict(project='nope', cid=CID, **ok)).status_code == 404
    assert web.post('/issues/ask-bob', data=dict(project='p1', cid='../evil', **ok)).status_code == 404
    assert web.post('/issues/ask-bob', data=dict(project='p1', cid='a' * 33, **ok)).status_code == 400
    assert web.post('/issues/ask-bob', data=dict(project='p1', question='Hi', version='0')).status_code == 400
    assert not (tmp_path / 'p1' / 'evil.json').exists()
    folder = tmp_path / 'p1' / 'conversations'
    folder.mkdir(exist_ok=True)
    (tmp_path / 'target.json').write_text('{"turns": []}')
    (folder / f'{"d" * 32}.json').symlink_to(tmp_path / 'target.json')
    assert web.post('/issues/ask-bob', data=dict(project='p1', cid='d' * 32, **ok)).status_code == 404
