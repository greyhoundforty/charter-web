"""Run against a disposable folder and the real embedded Beads CLI."""
import io
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

with TemporaryDirectory() as workspace:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app import Settings, create_app
    app = create_app(Settings(Path(workspace)))
    app.testing = True
    client = app.test_client()

    def post(url, data):
        response = client.post(url, data=data)
        assert response.status_code == 302, (url, response.status_code, response.data)
        return response.location

    def page(url):
        response = client.get(url)
        assert response.status_code == 200, response.data
        return response.get_data(as_text=True)

    first = post('/new', {'name': 'First project', 'IBM Sales Cloud': 'https://example.org/sale'})
    second = post('/new', {'name': 'Second project'})
    assert 'https://example.org/sale' in page('/')
    assert 'IBM Sales Cloud' in page(first+'/links')
    post(first+'/links', {'Box customer folder': 'https://example.org/box'})
    assert 'https://example.org/box' in page('/')
    post(first+'/links/add', {'label':'Architecture', 'url':'https://example.org/design'})
    post(first+'/links', {'href:Architecture':'https://example.org/revised'})
    assert 'https://example.org/revised' in page('/') and 'https://example.org/box' in page(first)
    assert client.post(first+'/links/add', data={'label':'architecture','url':'https://example.org'}).status_code == 409
    assert client.post(first+'/links/add', data={'label':'Bad','url':'javascript:alert(1)'}).status_code == 400
    post(first+'/tags', {'new_tag':'PowerVS'})
    assert 'https://cloud.ibm.com/docs/search?q=powervs' in page(first)
    post(second+'/tags', {'tag':'powervs'})
    custom_docs = 'https://cloud.ibm.com/docs/power-iaas?topic=power-iaas-on-cloud-architecture'
    post('/tags', {'action':'edit','tag':'powervs','url':custom_docs})
    assert all(custom_docs in page(url) for url in ('/',first,second,'/tags'))
    post(second+'/tags', {})
    assert custom_docs not in page(second) and custom_docs in page(first)
    post('/tags', {'tag':'cloud & edge'})
    assert 'search?q=cloud+%26+edge' in page('/tags')
    post(first+'/note', {'title':'Kickoff', 'body':'**First steps**'})
    assert '<strong>First steps</strong>' in page(first)
    project = Path(workspace) / first.split('/')[-1]
    tasks = project / 'tasks'
    def role():
        return subprocess.check_output(['git', 'config', '--local', 'beads.role'], cwd=tasks, text=True).strip()
    assert role() == 'maintainer'
    from web.notes import read_note
    path = next((project/'notes').glob('*.md'))
    before = read_note(path)
    edit = first+'/note/'+path.stem
    post(edit, {'version':before['updated'], 'title':'Kickoff', 'body':'Revised'})
    after = read_note(path)
    assert before['created'] == after['created'] and before['updated'] < after['updated']
    assert client.post(edit, data={'version':before['updated']}).status_code == 409
    post(first+'/docs', {'file':(io.BytesIO(b'brief'), 'brief.txt')})
    assert client.get(first+'/docs/brief.txt').data == b'brief'
    post(first+'/tasks', {'title':'Confirm scope'})
    second_id = second.split('/')[-1]
    assert client.post('/issues/new', data={'project':second_id, 'title':'Invalid', 'priority':'5'}).status_code == 400
    post('/issues/new', {'project':second_id, 'title':'Schedule review', 'priority':'1'})
    import json
    second_tasks = Path(workspace) / second_id / 'tasks'
    saved = json.loads(subprocess.check_output(['bd','list','--json'], cwd=second_tasks))[0]
    assert saved['title'] == 'Schedule review' and saved['priority'] == 1
    dashboard = page('/issues')
    assert 'Confirm scope' in dashboard and 'Schedule review' in dashboard
    assert 'Confirm scope' not in page('/issues?project='+second.split('/')[-1])
    import json

    from beads import BeadsCLI
    tid = json.loads(BeadsCLI().run(project,'list','--json'))[0]['id']
    subprocess.run(['bd','update',tid,'--status','in_progress'], cwd=tasks, check=True)
    post('/issues/sync', {'project':project.name, 'status':'in_progress'})
    assert 'Confirm scope' in page('/issues?status=in_progress')
    assert 'Confirm scope' not in page('/issues?status=open')
    assert 'Confirm scope' not in page('/issues?status=in_progress&project='+second.split('/')[-1])
    post(first+'/tasks', {'close':tid})
    dashboard = page('/issues')
    assert 'Confirm scope' in dashboard and 'Schedule review' in dashboard
    assert 'Confirm scope' not in page('/issues?status=open')
    assert 'Confirm scope' in page('/issues?status=closed')
    assert 'Confirm scope' in page(first+'?tab=tasks')
    from unittest.mock import patch
    with patch('beads.BeadsCLI.run', side_effect=AssertionError('Unexpected Beads cache miss')):
        assert 'Confirm scope' in page(first+'?tab=tasks')
    # A separate CLI process updates a tracker after the web cache is warm.
    host_issue = json.loads(subprocess.check_output(
        ['bd', 'create', '--title=Host task', '--type=task', '--json'], cwd=tasks, text=True))
    with patch('beads.BeadsCLI.run', side_effect=AssertionError('GET should only read snapshots')):
        assert 'Host task' not in page('/issues')
    post('/issues/sync', {})
    assert 'Host task' in page('/issues')
    subprocess.run(['bd', 'close', host_issue['id']], cwd=tasks, check=True, stdout=subprocess.DEVNULL)
    post('/issues/sync', {})
    assert 'Host task' not in page('/issues?status=open')
    subprocess.run(['git', 'config', '--local', 'beads.role', 'contributor'], cwd=tasks, check=True)
    from beads import configure_tracker
    configure_tracker(tasks)
    assert role() == 'contributor'
    print('PASS: two projects, links, Markdown, timestamps, uploads, Beads, filter and closure')
