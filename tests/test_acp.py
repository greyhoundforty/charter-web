import os
import sys
import textwrap
import time

import pytest

from bob_client import AcpBob, BobError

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
