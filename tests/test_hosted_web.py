import dataclasses
import io
import json
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, urlsplit

import pytest
from fakes import FakeOIDC, FakeTracker

import auth
import workspaces
from app import LOCAL_HOSTS, Settings, create_app
from web.common import root

HOST = 'https://charter.example.org'
SAM = dict(sub='sub-sam', email='sam@example.org', name='Sam Rivera')
LEE = dict(sub='sub-lee', email='lee@example.org', name='Lee Chen')


def hosted_settings(data, allowed=('sam@example.org', 'lee@example.org')):
    hosted = auth.HostedSettings(discovery_url='https://appid.example.org/.well-known/openid-configuration',
                                 client_id='client', client_secret='secret', secret_key='k' * 32,
                                 allowed_emails=frozenset(allowed))
    return Settings(data, hosted=hosted, allowed_hosts=LOCAL_HOSTS + ('charter.example.org',))


class Browser:
    """A test client that talks to the app the way a browser on https would, with its own cookies."""

    def __init__(self, app):
        self.app, self.client = app, app.test_client()

    def get(self, path, **kwargs):
        return self.client.get(path, base_url=kwargs.pop('base_url', HOST), **kwargs)

    def post(self, path, **kwargs):
        return self.client.post(path, base_url=kwargs.pop('base_url', HOST), **kwargs)

    def sign_in(self, next_url=None):
        response = self.get('/login' + (f'?next={next_url}' if next_url else ''), follow_redirects=True)
        assert response.status_code == 200, response.status_code
        return response


@pytest.fixture
def oidc():
    return FakeOIDC(SAM)


@pytest.fixture
def app(tmp_path, oidc):
    app = create_app(hosted_settings(tmp_path / 'data'), FakeTracker(), oidc=oidc)
    app.testing = True
    return app


@pytest.fixture
def web(app):
    return Browser(app)


def data(app):
    return app.config['CHARTER'].data_dir


# ---- signed out -----------------------------------------------------------------------------------------------

def test_signed_out_page_redirects_to_login_with_next(web):
    response = web.get('/tasks?status=open')
    assert response.status_code == 302
    location = urlsplit(response.headers['Location'])
    assert location.path == '/login' and parse_qs(location.query) == {'next': ['/tasks?status=open']}


@pytest.mark.parametrize('path', ['/', '/new', '/tags', '/import', '/meetings', '/nope', '/p/acme-12345678', '/tasks'])
def test_every_page_asks_for_sign_in(web, path):
    assert web.get(path).status_code == 302 and web.get(path).headers['Location'].startswith('/login')


def test_signed_out_post_gets_401(web):
    response = web.post('/new', data={'name': 'Acme'})
    assert response.status_code == 401 and 'Sign in' in response.get_data(as_text=True)


def test_healthz_and_static_need_no_sign_in(web):
    health = web.get('/healthz')
    assert health.status_code == 200 and health.get_data(as_text=True) == 'ok' and health.mimetype == 'text/plain'
    assert 'Set-Cookie' not in health.headers
    assert web.get('/static/style.css').status_code == 200


def test_signed_out_page_is_public(web):
    response = web.get('/signed-out')
    assert response.status_code == 200 and 'href="/login"' in response.get_data(as_text=True)


# ---- signing in -----------------------------------------------------------------------------------------------

def test_login_then_callback_creates_session_and_lands_on_next(web, oidc):
    response = web.get('/login?next=/tasks')
    assert response.status_code == 302 and response.headers['Location'].endswith('/auth/callback?code=ok')
    callback = web.get('/auth/callback?code=ok')
    assert callback.status_code == 302 and callback.headers['Location'] == '/tasks'
    assert web.get('/tasks').status_code == 200 and web.get('/').status_code == 200


def test_callback_refuses_people_not_on_the_list_and_sets_no_session(web, oidc):
    oidc.claims = dict(sub='sub-x', email='stranger@example.org', name='X')
    web.get('/login')
    response = web.get('/auth/callback?code=ok')
    assert response.status_code == 403 and 'not on the access list' in response.get_data(as_text=True)
    assert 'session=' not in ''.join(response.headers.getlist('Set-Cookie')).replace('session=;', '')
    assert web.get('/').headers['Location'].startswith('/login')


def test_a_provider_failure_signs_nobody_in(web, oidc):
    oidc.fail = True
    web.get('/login')
    response = web.get('/auth/callback?code=ok')
    assert response.status_code in (400, 403) and web.get('/').status_code == 302


def test_a_provider_that_cannot_be_reached_gives_a_clear_page(web, oidc):
    oidc.fail_start = True
    response = web.get('/login')
    assert response.status_code == 503 and 'sign-in service' in response.get_data(as_text=True)
    assert web.get('/').status_code == 302


@pytest.mark.parametrize('target', ['//evil.example', 'https://evil.example', '/\\evil', '///evil', 'javascript:x'])
def test_off_site_next_is_ignored(web, target):
    web.get('/login?next=' + target)
    callback = web.get('/auth/callback?code=ok')
    assert callback.status_code == 302 and callback.headers['Location'] == '/'


def test_session_cookie_flags(web):
    web.get('/login')
    cookie = web.get('/auth/callback?code=ok').headers['Set-Cookie']
    assert 'Secure' in cookie and 'HttpOnly' in cookie and 'SameSite=Lax' in cookie
    expires = parsedate_to_datetime(re.search(r'Expires=([^;]+)', cookie).group(1))
    assert timedelta(hours=11, minutes=50) < expires - datetime.now(timezone.utc) < timedelta(hours=12, minutes=10)


def test_the_session_ends_twelve_hours_after_sign_in_however_active_the_person_is(web):
    import time
    web.sign_in()
    assert web.get('/').status_code == 200
    with web.client.session_transaction(base_url=HOST) as session:
        session['iat'] = int(time.time()) - 13 * 3600
    assert web.get('/').status_code == 302
    web.sign_in()
    with web.client.session_transaction(base_url=HOST) as session:
        session['iat'] = int(time.time()) - 11 * 3600
    assert web.get('/').status_code == 200


@pytest.mark.parametrize('iat', [None, 'yesterday', -1, 10 ** 12, True, [], 0])
def test_a_session_without_a_sensible_sign_in_time_is_signed_out(web, iat):
    web.sign_in()
    with web.client.session_transaction(base_url=HOST) as session:
        if iat is None:
            session.pop('iat', None)
        else:
            session['iat'] = iat
    assert web.get('/').status_code == 302


def test_ordinary_requests_do_not_extend_the_cookie(web):
    web.sign_in()
    assert 'Set-Cookie' not in web.get('/').headers and 'Set-Cookie' not in web.get('/tags').headers


def test_a_new_sign_in_replaces_any_earlier_session(web, oidc):
    web.sign_in()
    oidc.claims = LEE
    web.sign_in()
    assert 'Lee Chen' in web.get('/').get_data(as_text=True) or 'lee@example.org' in web.get('/').get_data(as_text=True)


def test_removing_an_address_from_the_list_ends_access_on_the_next_request(web, app):
    web.sign_in()
    assert web.get('/').status_code == 200
    settings = app.config['CHARTER']
    app.config['CHARTER'] = dataclasses.replace(
        settings, hosted=dataclasses.replace(settings.hosted, allowed_emails=frozenset({'lee@example.org'})))
    assert web.get('/').status_code == 302


def test_a_tampered_cookie_is_signed_out(web):
    web.sign_in()
    cookie = web.client.get_cookie('session', domain='charter.example.org')
    assert cookie is not None
    web.client.set_cookie('session', cookie.value[:-3] + 'AAA', domain='charter.example.org')
    assert web.get('/').status_code == 302


def test_a_session_with_a_bad_workspace_id_is_refused(web):
    web.sign_in()
    with web.client.session_transaction(base_url=HOST) as session:
        session['uid'] = '../x'
    assert web.get('/').status_code == 302


def test_logout_clears_the_session_and_lands_on_signed_out(web):
    web.sign_in()
    response = web.post('/logout')
    assert response.status_code == 302 and response.headers['Location'].endswith('/signed-out')
    assert web.get('/').status_code == 302


def test_logout_refuses_other_origins(web):
    web.sign_in()
    response = web.post('/logout', headers={'Origin': 'https://evil.example'})
    assert response.status_code == 403 and web.get('/').status_code == 200


def test_banner_shows_email_and_sign_out_only_when_signed_in(web):
    assert 'Sign out' not in web.get('/signed-out').get_data(as_text=True)
    web.sign_in()
    page = web.get('/').get_data(as_text=True)
    assert 'sam@example.org' in page and 'Sign out' in page and 'action="/logout"' in page


def test_forwarded_headers_build_the_callback_address(app, oidc):
    web = Browser(app)
    web.get('/login', base_url='http://internal:8080', headers={
        'X-Forwarded-Proto': 'https', 'X-Forwarded-Host': 'charter.example.org'})
    assert oidc.redirect_uri == 'https://charter.example.org/auth/callback'


def test_other_host_names_are_still_refused(web):
    assert web.get('/', base_url='https://evil.example').status_code == 403


# ---- the private workspace ---------------------------------------------------------------------------------------

def test_first_sign_in_creates_the_workspace_and_projects_land_in_it(web, app):
    web.sign_in()
    uid = workspaces.user_id('sub-sam')
    assert (data(app) / 'users' / uid / 'profile.json').exists()
    response = web.post('/new', data={'name': 'Acme'})
    pid = response.headers['Location'].rsplit('/', 1)[-1]
    assert (data(app) / 'users' / uid / pid / 'project.json').exists()
    assert not (data(app) / pid).exists()


def test_uploaded_documents_land_in_the_workspace(web, app):
    web.sign_in()
    pid = web.post('/new', data={'name': 'Acme'}).headers['Location'].rsplit('/', 1)[-1]
    web.post(f'/p/{pid}/docs', data={'file': (io.BytesIO(b'hello'), 'brief.txt')}, content_type='multipart/form-data')
    uid = workspaces.user_id('sub-sam')
    assert (data(app) / 'users' / uid / pid / 'docs' / 'brief.txt').read_bytes() == b'hello'


def test_root_has_no_silent_fallback_to_the_data_folder_when_nobody_is_signed_in(app):
    with app.test_request_context('/'):
        with pytest.raises(RuntimeError):
            root()                                                 # nobody is signed in here: no silent fallback


def test_single_user_mode_is_untouched(tmp_path):
    app = create_app(Settings(tmp_path / 'data'), FakeTracker())
    app.testing = True
    client = app.test_client()
    assert client.get('/').status_code == 200 and client.get('/healthz').status_code == 404
    assert client.get('/login').status_code == 404
    with app.test_request_context('/'):
        assert root() == tmp_path / 'data'
    assert b'Sign out' not in client.get('/').data


# ---- nothing leaks to pages shown before sign-in -----------------------------------------------------------------

def test_signed_out_pages_show_nothing_from_any_workspace(web, app, oidc):
    web.sign_in()
    uid = workspaces.user_id('sub-sam')
    created = web.post('/new', data={'name': 'Secret Project', 'new_tag': 'secrettag'})
    pid = created.headers['Location'].rsplit('/', 1)[-1]
    (data(app) / 'users' / uid / 'quick-links.json').write_text(
        json.dumps([{'label': 'Private Link', 'url': 'https://private.example.org/'}]))
    shared = [{'label': 'Shared Link', 'url': 'https://shared.example.org/'}]
    (data(app) / 'quick-links.json').write_text(json.dumps(shared))
    assert 'Private Link' in web.get('/').get_data(as_text=True)
    stranger = Browser(app)
    oidc.claims = dict(sub='sub-x', email='stranger@example.org', name='X')
    stranger.get('/login')
    pages = [stranger.get('/signed-out'), stranger.post('/new', data={'name': 'x'}),
             stranger.get('/auth/callback?code=ok'), stranger.get('/', follow_redirects=True),
             stranger.get(f'/p/{pid}', follow_redirects=True)]
    assert [p.status_code for p in pages] == [200, 401, 403, 403, 403]
    for page in pages:
        text = page.get_data(as_text=True)
        for secret in ('Secret Project', 'secrettag', 'Private Link', 'private.example.org', 'Shared Link',
                       'shared.example.org', 'Quick links', pid):
            assert secret not in text, secret


def test_the_data_folders_own_quick_links_are_never_used_in_hosted_mode(web, app):
    shared = [{'label': 'Shared Link', 'url': 'https://shared.example.org/'}]
    (data(app) / 'quick-links.json').write_text(json.dumps(shared))
    web.sign_in()
    assert 'Shared Link' not in web.get('/').get_data(as_text=True)


# ---- the real Authlib client -------------------------------------------------------------------------------------

def test_real_authlib_client_registers_from_the_discovery_url(tmp_path, monkeypatch):
    import requests
    metadata = dict(issuer='https://appid.example.org', authorization_endpoint='https://appid.example.org/authorization',
                    token_endpoint='https://appid.example.org/token', userinfo_endpoint='https://appid.example.org/userinfo',
                    jwks_uri='https://appid.example.org/publickeys', response_types_supported=['code'],
                    code_challenge_methods_supported=['S256'])

    class Reply:
        status_code = 200

        def json(self):
            return metadata

        def raise_for_status(self):
            pass

    asked = []

    def fake(self, method, url, **kwargs):
        asked.append(url)
        return Reply()

    monkeypatch.setattr(requests.Session, 'request', fake)
    app = create_app(hosted_settings(tmp_path / 'data'), FakeTracker())            # no stand-in: the real client
    app.testing = True
    web = Browser(app)
    response = web.get('/login?next=/tasks')
    location = response.headers['Location']
    assert response.status_code == 302 and location.startswith('https://appid.example.org/authorization?')
    assert 'response_type=code' in location and 'client_id=client' in location and 'state=' in location
    assert 'nonce=' in location and 'code_challenge=' in location and 'code_challenge_method=S256' in location
    assert 'scope=openid+email+profile' in location or 'scope=openid%20email%20profile' in location
    assert 'redirect_uri=https%3A%2F%2Fcharter.example.org%2Fauth%2Fcallback' in location
    assert asked[0] == 'https://appid.example.org/.well-known/openid-configuration'


def test_every_endpoint_used_by_a_template_exists_in_hosted_mode(app):
    from pathlib import Path
    templates = Path(__file__).resolve().parents[1] / 'templates'
    used = {name for f in templates.glob('*.html') for name in re.findall(r"url_for\('([\w.]+)'", f.read_text())}
    assert used - set(app.view_functions) == set()
