import json

from errors import TrackerUnavailable


def make_project(client):
    client.post('/new', data={'name': 'Acme'})
    data_dir = client.application.config['CHARTER'].data_dir
    return next(p for p in data_dir.iterdir() if not p.name.startswith('.'))


def test_failed_tracker_is_recorded_not_500(client, monkeypatch):
    project = make_project(client)

    def fail(*args, **kwargs):
        raise TrackerUnavailable('boom')
    monkeypatch.setattr('app.bd', fail)
    response = client.post('/issues/sync', data={'project': project.name})
    assert response.status_code == 302
    assert json.loads((project / '.charter-issues.json').read_text())['failed'] is True


def test_bd_nonzero_exit_in_pool_thread_is_recorded(client, monkeypatch):
    """Exercise the real bd() failure path (it logs via current_app) inside a pool thread."""
    project = make_project(client)

    class Result:
        returncode, stdout, stderr = 1, '', 'tracker exploded'
    monkeypatch.setattr('app.subprocess.run', lambda *a, **k: Result())
    assert client.post('/issues/sync', data={'project': project.name}).status_code == 302
    assert json.loads((project / '.charter-issues.json').read_text())['failed'] is True
