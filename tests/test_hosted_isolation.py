"""Two signed-in people share one server and must never see or change each other's data."""
import io
import json
import re

import pytest
from export_bundle import bundle, project
from fakes import FakeOIDC, FakeTracker
from test_hosted_web import LEE, SAM, Browser, hosted_settings

import workspaces
from app import create_app

A, B = workspaces.user_id('sub-sam'), workspaces.user_id('sub-lee')
ZERO = '0' * 32


@pytest.fixture
def app(tmp_path):
    oidc = FakeOIDC(SAM)
    app = create_app(hosted_settings(tmp_path / 'data'), FakeTracker(), oidc=oidc)
    app.testing = True
    app.oidc = oidc
    return app


@pytest.fixture
def both(app):
    """Sam and Lee, each signed in with their own browser."""
    sam, lee = Browser(app), Browser(app)
    app.oidc.claims = SAM
    sam.get('/login', follow_redirects=True)
    app.oidc.claims = LEE
    lee.get('/login', follow_redirects=True)
    return sam, lee


def data(app):
    return app.config['CHARTER'].data_dir


def tree(folder):
    """Every file under ``folder`` with its bytes, to prove nothing changed."""
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob('*')) if p.is_file()}


def make_project(person, name='Acme', **form):
    response = person.post('/new', data={'name': name, **form})
    return response.headers['Location'].rsplit('/', 1)[-1]


def upload(person, pid, name, content):
    return person.post(f'/p/{pid}/docs', data={'file': (io.BytesIO(content), name)}, content_type='multipart/form-data')


def rich_project(person):
    """A project with a note, a document, a task and a tag, as a person would build one."""
    pid = make_project(person, 'Sams Secret Project', new_tag='secrettag')
    note = person.post(f'/p/{pid}/note', data={'title': 'Secret note', 'body': 'secret body'})
    nid = note.headers['Location'].rsplit('/', 1)[-1] if '/note/' in note.headers.get('Location', '') else None
    upload(person, pid, 'brief.txt', b'secret bytes')
    person.post(f'/p/{pid}/tasks', data={'title': 'Secret task', 'priority': '2'})
    return pid, nid


def test_people_see_only_their_own_projects_tags_and_tasks(both):
    sam, lee = both
    rich_project(sam)
    for path in ('/', '/tags', '/tasks'):
        page = lee.get(path).get_data(as_text=True)
        for secret in ('Sams Secret Project', 'secrettag', 'Secret task', 'sam@example.org', 'Sam Rivera'):
            assert secret not in page, (path, secret)
        assert lee.get(path).status_code == 200
    assert 'Sams Secret Project' in sam.get('/').get_data(as_text=True)


def test_another_persons_project_urls_are_404(both, app):
    sam, lee = both
    pid, _ = rich_project(sam)
    note_ids = [p.stem for p in (data(app) / 'users' / A / pid / 'notes').glob('*.md')]
    assert len(note_ids) == 1
    for path in (f'/p/{pid}', f'/p/{pid}?tab=documents', f'/p/{pid}?tab=tasks', f'/p/{pid}?tab=engagements',
                 f'/p/{pid}/note/{note_ids[0]}', f'/p/{pid}/note', f'/p/{pid}/docs/brief.txt', f'/p/{pid}/delete',
                 f'/p/{pid}/links', f'/p/{pid}/tags'):
        assert lee.get(path).status_code == 404, path
        assert sam.get(path).status_code == 200, path


def test_posts_to_another_persons_project_change_nothing(both, app):
    sam, lee = both
    pid, _ = rich_project(sam)
    before = tree(data(app) / 'users' / A)
    note_id = next(p.stem for p in (data(app) / 'users' / A / pid / 'notes').glob('*.md'))
    attempts = [
        (f'/p/{pid}/note', dict(title='x', body='y')),
        (f'/p/{pid}/note/{note_id}', dict(title='x', body='y', version='')),
        (f'/p/{pid}/tasks', dict(title='injected', priority='1')),
        (f'/p/{pid}/tasks/schedule', dict(task='task-abc', due='2027-01-01')),
        (f'/p/{pid}/links', {'IBM Sales Cloud': 'https://evil.example/'}),
        (f'/p/{pid}/links/add', dict(label='evil', url='https://evil.example/')),
        (f'/p/{pid}/tags', dict(new_tag='injected')),
        (f'/p/{pid}/tags/add', dict(new_tag='injected')),
        (f'/p/{pid}/delete', {}),
    ]
    for path, form in attempts:
        assert lee.post(path, data=form).status_code == 404, path
    assert lee.post(f'/p/{pid}/docs', data={'file': (io.BytesIO(b'x'), 'planted.txt')},
                    content_type='multipart/form-data').status_code == 404
    assert tree(data(app) / 'users' / A) == before
    assert not (data(app) / 'users' / B / pid).exists()


def test_every_project_route_404s_for_another_persons_project(both, app):
    sam, lee = both
    pid, _ = rich_project(sam)
    before = tree(data(app) / 'users' / A)
    checked = []
    for rule in app.url_map.iter_rules():
        if 'pid' not in rule.arguments:
            continue
        values = {}
        for argument in rule.arguments:
            values[argument] = {'pid': pid, 'name': 'brief.txt'}.get(argument, ZERO)
            if argument not in ('pid', 'name'):
                assert argument in ('nid', 'key', 'token'), f'no sample value for <{argument}> in {rule.rule}'
        path = rule.build(values, append_unknown=False)[1]
        for method in sorted(rule.methods - {'HEAD', 'OPTIONS'}):
            response = lee.client.open(path, method=method, base_url='https://charter.example.org',
                                       data={} if method == 'POST' else None)
            assert response.status_code == 404, (method, rule.rule, response.status_code)
            checked.append((method, rule.rule))
    assert len(checked) >= 20 and tree(data(app) / 'users' / A) == before


def test_routes_not_keyed_on_a_project_id_ignore_another_persons_project_id(both, app):
    sam, lee = both
    pid, _ = rich_project(sam)
    before = tree(data(app) / 'users' / A)
    tracker = app.extensions['charter'].tracker
    tracker.calls.clear()
    for path in (f'/tasks?project={pid}', f'/issues?project={pid}&status=open', f'/tasks?project={pid}&partial=1'):
        page = lee.get(path, follow_redirects=True)
        text = page.get_data(as_text=True)
        assert 'Secret task' not in text and 'Sams Secret Project' not in text and pid not in text.split('<main>')[-1]
    for path in ('/tasks/new', '/tasks/sync'):
        assert lee.post(path, data={'project': pid, 'title': 'injected', 'priority': '2'}).status_code == 404
    assert tree(data(app) / 'users' / A) == before
    assert 'list_all' not in tracker.calls and 'create' not in tracker.calls


def test_documents_are_kept_in_separate_workspaces(both, app):
    sam, lee = both
    sams, lees = make_project(sam, 'Acme'), make_project(lee, 'Acme')
    upload(sam, sams, 'brief.txt', b'from sam')
    upload(lee, lees, 'brief.txt', b'from lee')
    assert sam.get(f'/p/{sams}/docs/brief.txt').data == b'from sam'
    assert lee.get(f'/p/{lees}/docs/brief.txt').data == b'from lee'
    assert lee.get(f'/p/{sams}/docs/brief.txt').status_code == 404
    assert (data(app) / 'users' / A / sams / 'docs' / 'brief.txt').read_bytes() == b'from sam'
    assert (data(app) / 'users' / B / lees / 'docs' / 'brief.txt').read_bytes() == b'from lee'


def test_two_people_can_use_the_same_project_name(both):
    sam, lee = both
    make_project(sam, 'Acme')
    make_project(lee, 'Acme')
    for person in (sam, lee):
        assert len(re.findall(r'class="cardname"', person.get('/').get_data(as_text=True))) == 1


def test_tag_directories_are_separate(both):
    sam, lee = both
    sam.post('/tags', data={'tag': 'only-sams', 'url': ''})
    assert 'only-sams' in sam.get('/tags').get_data(as_text=True)
    assert 'only-sams' not in lee.get('/tags').get_data(as_text=True)


def test_quick_links_are_per_person(both, app):
    sam, lee = both
    (data(app) / 'users' / A / 'quick-links.json').write_text(json.dumps([{'label': 'Sams Link', 'url': 'https://s.example.org/'}]))
    assert 'Sams Link' in sam.get('/').get_data(as_text=True)
    page = lee.get('/').get_data(as_text=True)
    assert 'Sams Link' not in page and 'Quick links' not in page


def export(*names):
    return bundle(*[project(name) for name in names])


def stage(person, *names):
    response = person.post('/import', data={'file': (io.BytesIO(export(*names)), 'e.json')},
                           content_type='multipart/form-data')
    assert response.status_code == 302
    return response.headers['Location']


def test_imports_are_private_to_the_person(both, app):
    sam, lee = both
    location = stage(sam, 'Imported Acme')
    token = location.rsplit('/', 1)[-1]
    assert (data(app) / 'users' / A / '.imports' / f'{token}.json').exists()
    assert not (data(app) / 'users' / B / '.imports').exists()
    assert lee.get(location).status_code == 404
    assert lee.post(location, data={'project': ['0']}).status_code == 404
    assert 'Imported Acme' in sam.get(location).get_data(as_text=True)
    sam.post(location, data={'project': ['0']})
    assert 'Imported Acme' in sam.get('/').get_data(as_text=True)
    assert 'Imported Acme' not in lee.get('/').get_data(as_text=True)
    assert [p.name for p in (data(app) / 'users' / B).iterdir() if p.is_dir() and not p.name.startswith('.')] == []


def test_imports_by_two_people_do_not_mix_names(both):
    sam, lee = both
    for person in (sam, lee):
        location = stage(person, 'Acme')
        page = person.get(location).get_data(as_text=True)
        assert 'Already exists' not in page
        person.post(location, data={'project': ['0']})
    for person in (sam, lee):
        names = re.findall(r'class="cardname"[^>]*title="([^"]*)"', person.get('/').get_data(as_text=True))
        assert names == ['Acme']
