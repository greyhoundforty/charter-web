import importlib
import sys
from pathlib import Path

import pytest
from fakes import FakeTracker
from jinja2 import TemplateSyntaxError

import web
from app import Settings, create_app

TEMPLATES = sorted(p.name for p in (Path(__file__).resolve().parents[1] / 'templates').glob('*.html'))


def make(tmp_path, **settings):
    app = create_app(Settings(tmp_path, background_sync=False, **settings), tracker=FakeTracker())
    app.testing = True
    return app


def forbid_reading_templates(app, monkeypatch):
    """Make any further read of a template from disk an error: a page can then only come from memory."""
    def refuse(environment, template):
        raise AssertionError(f'{template} was read from disk after startup')
    monkeypatch.setattr(app.jinja_env.loader, 'get_source', refuse)


def visit_every_kind_of_page(client):
    pid = client.post('/new', data={'name': 'Acme'}).location.rsplit('/', 1)[-1]
    client.post(f'/p/{pid}/note', data={'title': 'T', 'body': 'b'})
    pages = ['/', '/new', '/tags', '/issues', '/issues?partial=1', '/nope', '/p/Bad_Slug',
             f'/p/{pid}', f'/p/{pid}?tab=documents', f'/p/{pid}?tab=tasks', f'/p/{pid}?tab=engagements',
             f'/p/{pid}?tab=engagements&day=2026-12-17', f'/p/{pid}/links', f'/p/{pid}/tags', f'/p/{pid}/note',
             f'/p/{pid}/delete']
    return {page: client.get(page).status_code for page in pages}


def test_nothing_is_compiled_until_needed_by_default(tmp_path):
    app = make(tmp_path)
    assert app.config['CHARTER'].preload_templates is False and len(app.jinja_env.cache) == 0


def test_with_preloading_every_template_is_compiled_at_startup(tmp_path):
    app = make(tmp_path, preload_templates=True)
    assert sorted(app.jinja_env.list_templates()) == TEMPLATES and len(TEMPLATES) >= 16
    assert len(app.jinja_env.cache) >= len(TEMPLATES)


def test_a_preloaded_server_serves_every_page_without_touching_the_disk_again(tmp_path, monkeypatch):
    app = make(tmp_path, preload_templates=True)
    forbid_reading_templates(app, monkeypatch)
    results = visit_every_kind_of_page(app.test_client())
    assert set(results.values()) <= {200, 404} and list(results.values()).count(200) >= 14


def test_without_preloading_the_same_server_reads_templates_late(tmp_path, monkeypatch):
    """What preloading prevents: the first page rendered after an update reads whatever is on disk by then."""
    app = make(tmp_path)
    forbid_reading_templates(app, monkeypatch)
    with pytest.raises(AssertionError, match='was read from disk after startup'):
        app.test_client().get('/')


def test_a_template_that_does_not_compile_fails_at_startup_not_on_a_request(tmp_path, monkeypatch):
    app = make(tmp_path)
    monkeypatch.setattr(app.jinja_env, 'list_templates', lambda *a, **k: ['broken.html'])
    monkeypatch.setattr(app.jinja_env.loader, 'get_source', lambda environment, name: ('{% if %}', name, lambda: True))
    with pytest.raises(TemplateSyntaxError):
        web.preload_templates(app)


def test_preloading_is_off_unless_asked_for(monkeypatch, tmp_path):
    monkeypatch.setenv('CHARTER_DATA', str(tmp_path))
    assert Settings.from_env().preload_templates is False
    assert Settings.from_env(preload_templates=True).preload_templates is True


def test_the_server_entry_point_turns_it_on(monkeypatch, tmp_path):
    monkeypatch.setenv('CHARTER_DATA', str(tmp_path))
    monkeypatch.delitem(sys.modules, 'wsgi', raising=False)
    server = importlib.import_module('wsgi')
    try:
        settings = server.app.config['CHARTER']
        assert settings.preload_templates is True and settings.background_sync is True
        assert len(server.app.jinja_env.cache) >= len(TEMPLATES)
    finally:
        server.app.extensions['charter'].syncer.stop()
        sys.modules.pop('wsgi', None)
