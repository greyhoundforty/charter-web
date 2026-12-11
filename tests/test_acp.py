import os
import sys
import textwrap
import time

import pytest

from bob_client import AcpBob, BobError, RpcError, describe_rpc_error, error_details

FAKE = textwrap.dedent('''
    import json, os, sys, time
    mode = sys.argv[1]
    if len(sys.argv) > 2:
        open(sys.argv[2], 'w').write(str(os.getpid()))

    def emit(**data):
        print(json.dumps(dict(jsonrpc='2.0', **data)), flush=True)

    def chunk(text):
        emit(method='session/update', params={'update': {'sessionUpdate': 'agent_message_chunk',
                                                          'content': {'type': 'text', 'text': text}}})
    for line in sys.stdin:
        msg = json.loads(line)
        method = msg['method']
        if method == 'initialize':
            if mode == 'eof':
                sys.exit(0)
            result = {'protocolVersion': 1}
        elif method == 'session/new':
            if mode == 'rpc_error':
                emit(id=msg['id'], error={'code': -1, 'message': 'not trusted'})
                continue
            result = {'sessionId': 's1'}
        else:
            if mode == 'hang':
                time.sleep(30)
            if mode in ('apikey', 'other_details', 'no_data'):
                details = {'apikey': 'ApiKeyError: {"id":"harness","title":"Request Failed",'
                                     '"description":"Invalid or expired API key."}',
                           'other_details': 'RateLimitError:   slow\\n down'}.get(mode)
                error = {'code': -32603, 'message': 'Internal error'}
                if details:
                    error['data'] = {'details': details}
                emit(id=msg['id'], error=error)
                continue
            if mode == 'garbage':
                print('not json', flush=True)
                continue
            if mode == 'nonobject':
                print('123', flush=True)
                continue
            if mode == 'notify':
                emit(method='_bob/status', params={})
                emit(method='_bob/other')
                emit(method='session/update', params={'update': {'sessionUpdate': 'tool_call'}})
                emit(id=777, result='response to a different request')
            if mode in ('permission', 'unsupported'):
                name = 'session/request_permission' if mode == 'permission' else 'fs/read_text_file'
                emit(id=99, method=name, params={})
                answer = json.loads(sys.stdin.readline())
                if mode == 'permission':
                    ok = answer.get('result') == {'outcome': {'outcome': 'cancelled'}}
                else:
                    ok = answer.get('error', {}).get('code') == -32601
                if not ok:
                    emit(id=msg['id'], error={'code': -2, 'message': 'bad answer ' + json.dumps(answer)})
                    continue
            if mode == 'empty':
                emit(id=msg['id'], result={'stopReason': 'end_turn'})
                continue
            if mode == 'refusal':
                chunk('partial')
                emit(id=msg['id'], result={'stopReason': 'refusal'})
                continue
            if mode == 'echo':
                chunk(msg['params']['prompt'][0]['text'])
            else:
                chunk('Hello'); chunk(', world')
            result = {'stopReason': 'end_turn'}
        emit(id=msg['id'], result=result)
''')


@pytest.fixture
def bob(tmp_path):
    script = tmp_path / 'fake_bob.py'
    script.write_text(FAKE)

    def make(mode, *extra, **kwargs):
        return AcpBob(command=(sys.executable, str(script), mode, *extra), **kwargs)
    return make


TURNS = [dict(question='Hi')]


def test_reply_joins_streamed_chunks(bob, tmp_path):
    assert bob('ok').reply(tmp_path, TURNS) == 'Hello, world'


def test_unrelated_notifications_and_foreign_responses_are_ignored(bob, tmp_path):
    assert bob('notify').reply(tmp_path, TURNS) == 'Hello, world'


def test_permission_requests_are_declined(bob, tmp_path):
    assert bob('permission').reply(tmp_path, TURNS) == 'Hello, world'


def test_unknown_peer_requests_get_method_not_found(bob, tmp_path):
    assert bob('unsupported').reply(tmp_path, TURNS) == 'Hello, world'


def test_prompt_is_built_with_the_history_budget(bob, tmp_path):
    turns = [dict(question=f'q{i}', reply='x' * 200) for i in range(5)] + [dict(question='now')]
    text = bob('echo', history_chars=500).reply(tmp_path, turns)
    assert text.endswith('Current question:\nnow') and 'omitted for length' in text and 'q4' in text


@pytest.mark.parametrize('mode, message', [
    ('rpc_error', 'Bob declined session/new: not trusted'),
    ('eof', 'Bob Shell exited before completing the reply'),
    ('garbage', 'The local Bob Shell connection ended unexpectedly.'),
    ('nonobject', 'The local Bob Shell connection ended unexpectedly.'),
    ('empty', 'Bob ended the turn without a complete text reply.'),
    ('refusal', 'Bob ended the turn without a complete text reply.'),
])
def test_failures_become_bob_errors_with_user_facing_messages(bob, tmp_path, mode, message):
    with pytest.raises(BobError, match=message):
        bob(mode).reply(tmp_path, TURNS)


def test_timeout(bob, tmp_path):
    with pytest.raises(BobError, match='took longer than 1 seconds'):
        bob('hang', timeout=1).reply(tmp_path, TURNS)


@pytest.mark.parametrize('mode, kwargs', [('hang', dict(timeout=1)), ('rpc_error', {}), ('ok', {})])
def test_child_process_is_always_reaped(bob, tmp_path, mode, kwargs):
    pidfile = tmp_path / 'pid'
    try:
        bob(mode, str(pidfile), **kwargs).reply(tmp_path, TURNS)
    except BobError:
        pass
    pid = int(pidfile.read_text())
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    pytest.fail('bob child process is still running')


def test_missing_binary(tmp_path):
    with pytest.raises(BobError, match='could not start Bob Shell'):
        AcpBob(command=('definitely-not-installed-bob',)).reply(tmp_path, TURNS)


# ---- credential and other Bob errors ---------------------------------------------------------------------

SECRET = 'sk-test-9f8e7d6c5b4a'


def test_rejected_env_key_says_how_to_fix_it_and_never_shows_the_key(bob, tmp_path, monkeypatch):
    monkeypatch.setenv('BOB_API_KEY', SECRET)
    with pytest.raises(BobError) as caught:
        bob('apikey').reply(tmp_path, TURNS)
    message = str(caught.value)
    assert 'BOB_API_KEY' in message and 'Invalid or expired API key.' in message
    assert 'Unset it' in message and 'Bob sign-in' in message
    assert SECRET not in message and 'Internal error' not in message


def test_rejected_login_without_an_env_key_says_to_sign_in(bob, tmp_path, monkeypatch):
    monkeypatch.delenv('BOB_API_KEY', raising=False)
    with pytest.raises(BobError) as caught:
        bob('apikey').reply(tmp_path, TURNS)
    message = str(caught.value)
    assert 'Sign in again by running bob' in message and 'Invalid or expired API key.' in message
    assert 'BOB_API_KEY' not in message


def test_other_errors_include_bobs_details_on_one_line(bob, tmp_path):
    with pytest.raises(BobError) as caught:
        bob('other_details').reply(tmp_path, TURNS)
    assert str(caught.value) == 'Bob declined session/prompt: Internal error (RateLimitError: slow down)'


def test_errors_without_details_keep_the_plain_message(bob, tmp_path):
    with pytest.raises(BobError) as caught:
        bob('no_data').reply(tmp_path, TURNS)
    assert str(caught.value) == 'Bob declined session/prompt: Internal error'


def test_full_error_is_logged_for_the_operator(bob, tmp_path, caplog):
    with caplog.at_level('WARNING', logger='charter.bob'), pytest.raises(BobError):
        bob('apikey').reply(tmp_path, TURNS)
    assert 'session/prompt' in caplog.text and '-32603' in caplog.text and 'Invalid or expired API key.' in caplog.text


@pytest.mark.parametrize('data, expected', [
    (None, ''), ('text', ''), ([], ''), ({}, ''), ({'details': None}, ''),
    ({'details': 'plain failure'}, 'plain failure'),
    ({'details': 'X: {"description": "from json", "title": "t"}'}, 'from json'),
    ({'details': 'X: {"title": "only title"}'}, 'only title'),
    ({'details': 'X: {not json at all'}, 'X: {not json at all'),
    ({'details': 'X: {"other": 1}'}, 'X: {"other": 1}'),
    ({'details': 'a\n  b\t c'}, 'a b c'),
])
def test_error_details_shapes(data, expected):
    assert error_details(data) == expected


def test_error_details_are_truncated():
    text = error_details({'details': 'x' * 1000}, limit=50)
    assert len(text) == 50 and text.endswith('…')


@pytest.mark.parametrize('details', ['ApiKeyError: nope', 'apikey missing', 'Invalid API key', 'API_KEY rejected'])
def test_credential_errors_are_recognised_in_several_spellings(details):
    exc = RpcError('session/prompt', 'Internal error', -32603, {'details': details})
    assert 'rejected' in describe_rpc_error(exc, environ={}) and 'Internal error' not in describe_rpc_error(exc, {})


def test_describe_uses_the_given_environment_not_the_process_one(monkeypatch):
    monkeypatch.setenv('BOB_API_KEY', SECRET)
    exc = RpcError('session/prompt', 'Internal error', -32603, {'details': 'ApiKeyError: x'})
    assert 'BOB_API_KEY' not in describe_rpc_error(exc, environ={})
    assert 'BOB_API_KEY' in describe_rpc_error(exc, environ={'BOB_API_KEY': SECRET})
