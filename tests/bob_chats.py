"""Exercise the complete chat UI and ACP exchange without sending a real prompt."""
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))

with TemporaryDirectory() as temp:
    workspace = Path(temp) / 'projects'
    os.environ['CHARTER_DATA'] = str(workspace)
    fake = Path(temp) / 'bob'
    fake.write_text('''#!/usr/bin/env python3
import json, sys
def emit(**data):
    print(json.dumps(dict(jsonrpc='2.0', **data)), flush=True)
for line in sys.stdin:
    message = json.loads(line)
    method = message['method']
    if method == 'initialize':
        result = {'protocolVersion':1}
    elif method == 'session/new':
        assert message['params']['_meta']['bob/mode'] == 'ask'
        result = {'sessionId':'test-session'}
    elif method == 'session/prompt':
        prompt = message['params']['prompt'][0]['text']
        if 'Follow-up' in prompt:
            assert 'First question' in prompt and 'First answer' in prompt
        for chunk in ('Follow-up' if 'Follow-up' in prompt else 'First', ' answer'):
            update = {'sessionUpdate':'agent_message_chunk','content':{'type':'text','text':chunk}}
            emit(method='session/update', params={'update':update})
        result = {'stopReason':'end_turn'}
    emit(id=message['id'],result=result)
''')
    fake.chmod(0o700)
    os.environ['PATH'] = str(fake.parent) + os.pathsep + os.environ['PATH']
    from app import create_app
    app = create_app()
    for name in ('one','two'):
        directory = workspace / name
        directory.mkdir(parents=True)
        (directory/'project.json').write_text(json.dumps({'name':name, 'created':'2026-01-01T00:00:00Z'}))
        (directory/'links.json').write_text('{}')
    client = app.test_client()
    cid = 'a'*32
    url = '/p/one/conversations/'+cid
    data = dict(project='one',cid=cid,question='First question',version='0')
    assert client.post('/issues/ask-bob',data=data).location == url
    assert b'First answer' in client.get(url).data
    assert client.post('/issues/ask-bob',data=data).status_code == 409
    assert client.post(url,data=dict(question='Follow-up question',version='1')).location == url
    assert b'Follow-up answer' in client.get(url).data
    assert b'First question' in client.get('/p/one/conversations?q=Follow-up').data
    assert client.get(url.replace('/one/','/two/')).status_code == 404
    fake.unlink()
    os.environ['PATH'] = temp
    assert client.post(url,data=dict(question='Offline question',version='2')).location == url
    assert b'Charter could not start Bob Shell' in client.get(url).data
    subprocess.run([sys.executable,'-c',
        "from app import create_app; page=create_app().test_client().get("+repr(url)+").data; "
        "assert all(s in page for s in (b'First answer', b'Follow-up answer', b'Offline question'))"],
        cwd=root,check=True)
    print('PASS: ACP text replies, follow-up context, duplicate send, offline history, '
          'project isolation, search and restart')
