import pytest

from errors import Conflict, DomainError, NotFound, TrackerUnavailable, ValidationError


def test_domain_errors_carry_http_status():
    assert [e.status for e in (ValidationError, NotFound, Conflict, TrackerUnavailable)] == [400, 404, 409, 503]
    assert all(issubclass(e, DomainError) for e in (ValidationError, NotFound, Conflict, TrackerUnavailable))


def test_validation_error_renders_message(client):
    response = client.post('/new', data={'name': ''})
    assert response.status_code == 400
    assert b'Enter a name between 1 and 120 characters.' in response.data
    assert b'Bad Request' in response.data


def test_not_found_uses_default_description(client):
    response = client.get('/p/missing')
    assert response.status_code == 404
    assert b'Not Found' in response.data


def test_conflict_status(client):
    client.post('/new', data={'name': 'Acme'})
    project = next(p for p in client.application.config['CHARTER'].data_dir.iterdir() if not p.name.startswith('.'))
    url = f'/p/{project.name}/links/add'
    assert client.post(url, data={'label': 'Docs', 'url': 'https://example.org'}).status_code == 302
    assert client.post(url, data={'label': 'docs', 'url': 'https://example.org'}).status_code == 409


def test_tracker_failure_is_503(client, monkeypatch):
    client.post('/new', data={'name': 'Acme'})
    pid = next(p.name for p in client.application.config['CHARTER'].data_dir.iterdir() if not p.name.startswith('.'))

    def fail(*args, **kwargs):
        raise TrackerUnavailable('The issue tracker could not finish this operation. Please retry.')
    monkeypatch.setattr('beads.BeadsCLI.run', fail)
    response = client.post(f'/p/{pid}/tasks', data={'title': 'x'})
    assert response.status_code == 503
    assert b'Please retry' in response.data


@pytest.mark.parametrize('priority', ['5', 'x'])
def test_bad_priority_is_400(client, priority):
    client.post('/new', data={'name': 'Acme'})
    pid = next(p.name for p in client.application.config['CHARTER'].data_dir.iterdir() if not p.name.startswith('.'))
    assert client.post('/issues/new', data={'project': pid, 'title': 't', 'priority': priority}).status_code == 400
