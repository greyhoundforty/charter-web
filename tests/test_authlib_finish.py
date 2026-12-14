"""The real Authlib client against a stub provider that signs real tokens (RS256)."""
import json
import time
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from fakes import FakeTracker
from joserfc import jwt
from joserfc.jwk import RSAKey
from test_hosted_web import Browser, hosted_settings

import workspaces
from app import create_app

ISS = 'https://appid.example.org'
KEY = RSAKey.generate_key(2048, parameters={'kid': 'k1'})
META = dict(issuer=ISS, authorization_endpoint=ISS + '/authorization', token_endpoint=ISS + '/token',
            userinfo_endpoint=ISS + '/userinfo', jwks_uri=ISS + '/publickeys', response_types_supported=['code'],
            id_token_signing_alg_values_supported=['RS256'], code_challenge_methods_supported=['S256'])
VICTIM = 'victim@example.org'


class Reply:
    status_code = 200

    def __init__(self, body):
        self.body, self.headers = body, {'content-type': 'application/json'}
        self.text = json.dumps(body)
        self.content = self.text.encode()

    def json(self):
        return self.body

    def raise_for_status(self):
        pass


@pytest.fixture
def provider(monkeypatch):
    state = dict(id_claims=None, userinfo={}, sign_key=KEY)

    def fake(self, method, url, **kwargs):
        if url.endswith('openid-configuration'):
            return Reply(META)
        if url.endswith('/publickeys'):
            return Reply({'keys': [KEY.as_dict(private=False)]})
        if url.endswith('/token'):
            token = {'access_token': 'at', 'token_type': 'Bearer', 'expires_in': 3600}
            if state['id_claims'] is not None:
                token['id_token'] = jwt.encode({'alg': 'RS256', 'kid': 'k1'}, state['id_claims'], state['sign_key'])
            return Reply(token)
        if url.endswith('/userinfo'):
            return Reply(state['userinfo'])
        raise AssertionError(url)

    monkeypatch.setattr(requests.Session, 'request', fake)
    return state


@pytest.fixture
def app(tmp_path, provider):
    app = create_app(hosted_settings(tmp_path / 'data', allowed=(VICTIM,)), FakeTracker())
    app.testing = True
    return app


def attempt(app, provider, id_claims=None, userinfo=None):
    """Sign in once. ``id_claims`` maps (nonce, now) to the ID token's claims, or is None for no token."""
    web = Browser(app)
    query = parse_qs(urlsplit(web.get('/login').headers['Location']).query)
    now = int(time.time())
    provider['id_claims'] = id_claims(query['nonce'][0], now) if id_claims else None
    provider['userinfo'] = userinfo or {}
    response = web.get(f'/auth/callback?code=c&state={query["state"][0]}')
    return web, response


def token(**over):
    def make(nonce, now):
        return dict(dict(iss=ISS, aud='client', sub='sub-1', nonce=nonce, iat=now, exp=now + 300), **over)
    return make


def signed_in(web):
    return web.get('/tags').status_code == 200


def test_a_good_token_with_an_email_signs_in(app, provider):
    web, response = attempt(app, provider, token(email=VICTIM))
    assert response.status_code == 302 and signed_in(web)
    assert (app.config['CHARTER'].data_dir / 'users' / workspaces.user_id('sub-1')).is_dir()


def test_the_email_may_come_from_userinfo_when_the_subject_matches(app, provider):
    web, response = attempt(app, provider, token(), userinfo=dict(sub='sub-1', email=VICTIM))
    assert response.status_code == 302 and signed_in(web)


def test_userinfo_for_a_different_subject_is_refused(app, provider):
    web, response = attempt(app, provider, token(sub='attacker-sub'), userinfo=dict(sub='victim-sub', email=VICTIM))
    assert response.status_code in (400, 403) and not signed_in(web)
    assert not (app.config['CHARTER'].data_dir / 'users' / workspaces.user_id('victim-sub')).exists()


def test_a_token_response_without_an_id_token_is_refused(app, provider):
    web, response = attempt(app, provider, None, userinfo=dict(sub='victim-sub', email=VICTIM))
    assert response.status_code in (400, 403) and not signed_in(web)


def test_userinfo_cannot_overrule_the_id_tokens_unverified_email(app, provider):
    web, response = attempt(app, provider, token(email_verified=False),
                            userinfo=dict(sub='sub-1', email=VICTIM, email_verified=True))
    assert response.status_code in (400, 403) and not signed_in(web)


def test_userinfo_cannot_overrule_an_email_the_id_token_already_has(app, provider):
    web, response = attempt(app, provider, token(email='stranger@example.org'),
                            userinfo=dict(sub='sub-1', email=VICTIM))
    assert response.status_code == 403 and not signed_in(web)


@pytest.mark.parametrize('label, over', [
    ('expired', lambda n, t: dict(exp=t - 1000, iat=t - 2000)),
    ('wrong audience', lambda n, t: dict(aud='someone-else')),
    ('wrong issuer', lambda n, t: dict(iss='https://evil.example')),
    ('wrong nonce', lambda n, t: dict(nonce='not-the-nonce')),
])
def test_bad_tokens_are_refused(app, provider, label, over):
    def claims(nonce, now):
        return dict(dict(iss=ISS, aud='client', sub='sub-1', nonce=nonce, iat=now, exp=now + 300, email=VICTIM),
                    **over(nonce, now))
    web, response = attempt(app, provider, claims)
    assert response.status_code == 400 and not signed_in(web), label


def test_a_token_signed_by_another_key_is_refused(app, provider):
    provider['sign_key'] = RSAKey.generate_key(2048, parameters={'kid': 'k1'})
    web, response = attempt(app, provider, token(email=VICTIM))
    assert response.status_code == 400 and not signed_in(web)
