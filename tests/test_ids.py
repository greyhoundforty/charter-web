import pytest

from ids import is_hex32, is_slug

SLUGS = [('abc-123', True), ('a', True), ('-a', False), ('A', False), ('a/b', False), ('', False)]


@pytest.mark.parametrize('value, ok', SLUGS)
def test_slug(value, ok):
    assert is_slug(value) is ok


HEXES = [('a' * 32, True), ('A' * 32, False), ('a' * 31, False), ('a' * 33, False), ('../' + 'a' * 29, False)]


@pytest.mark.parametrize('value, ok', HEXES)
def test_hex32(value, ok):
    assert is_hex32(value) is ok


@pytest.fixture
def project(client):
    client.post('/new', data={'name': 'Acme'})
    return next(p.name for p in client.application.config['CHARTER'].data_dir.iterdir() if not p.name.startswith('.'))


def test_bad_ids_in_urls_404(client, project):
    assert client.get('/p/Bad_Slug').status_code == 404
    assert client.get(f'/p/{project}/conversations/nothex').status_code == 404
    assert client.get(f'/p/{project}/note/nothex').status_code == 404
    assert client.post(f'/p/{project}/note/nothex', data={'title': 't'}).status_code == 404
    assert client.get(f'/p/{project}/conversations/{"a" * 32}').status_code == 404   # valid id, no chat yet


def test_form_supplied_chat_id_is_still_validated(client, project):
    data = {'project': project, 'cid': '../evil', 'question': 'q', 'version': '0'}
    response = client.post('/issues/ask-bob', data=data)
    assert response.status_code == 404
    assert not (client.application.config['CHARTER'].data_dir / project / 'evil.json').exists()
