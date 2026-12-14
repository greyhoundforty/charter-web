import pytest

import auth
import workspaces
from errors import Forbidden

ALLOWED = frozenset({'sam@example.org', 'lee@example.org'})
REFUSED = 'Your account is not on the access list for this Charter.'


def claims(**over):
    return {**dict(sub='sub-1', email='sam@example.org', name='Sam Rivera', email_verified=True), **over}


def test_identity_from_valid_claims():
    who = auth.identity_from_claims(claims(), ALLOWED)
    assert who == auth.Identity(uid=workspaces.user_id('sub-1'), email='sam@example.org', name='Sam Rivera')


@pytest.mark.parametrize('email', ['SAM@example.org', ' Sam@Example.Org ', 'sam@EXAMPLE.ORG'])
def test_email_match_ignores_case_and_spaces(email):
    assert auth.identity_from_claims(claims(email=email), ALLOWED).email == 'sam@example.org'


@pytest.mark.parametrize('bad', [
    claims(email='stranger@example.org'), claims(email=None), claims(email=''), claims(email=5),
    claims(email=['sam@example.org']),
    claims(sub=None), claims(sub=''), claims(sub=7), claims(email_verified=False), claims(email_verified='false'),
    claims(email_verified='FALSE'), claims(email='sam@example.org.evil.example'), claims(email='sam@example.org\nx'),
    {}, {'sub': 'x'}, {'email': 'sam@example.org'},
])
def test_refusals_share_one_message(bad):
    with pytest.raises(Forbidden) as caught:
        auth.identity_from_claims(bad, ALLOWED)
    assert caught.value.message == REFUSED


@pytest.mark.parametrize('claims_in', [None, 'text', 5, [], ('a', 'b')])
def test_claims_that_are_not_a_mapping_are_refused(claims_in):
    with pytest.raises(Forbidden):
        auth.identity_from_claims(claims_in, ALLOWED)


@pytest.mark.parametrize('verified', [True, 'true', 'TRUE', ' true ', None])
def test_verified_true_or_absent_is_fine(verified):
    assert auth.identity_from_claims(claims(email_verified=verified), ALLOWED).email == 'sam@example.org'
    absent = claims()
    del absent['email_verified']
    assert auth.identity_from_claims(absent, ALLOWED).email == 'sam@example.org'


@pytest.mark.parametrize('name', [None, '', '   ', 5, ['x']])
def test_name_falls_back_to_email(name):
    assert auth.identity_from_claims(claims(name=name), ALLOWED).name == 'sam@example.org'


@pytest.mark.parametrize('verified', [0, 1, 'no', 'yes', 'unverified', '', 'false', 'True!', [], {}, 'null'])
def test_anything_but_true_is_refused(verified):
    with pytest.raises(Forbidden):
        auth.identity_from_claims(claims(email_verified=verified), ALLOWED)


@pytest.mark.parametrize('email', ['\u212Aate@example.org', 'sam@example.org\u200b', 'sam@ex\u0430mple.org',
                                   'ｓam@example.org'])
def test_non_ascii_addresses_never_match_the_list(email):
    with pytest.raises(Forbidden):
        auth.identity_from_claims(claims(email=email), frozenset({'kate@example.org', 'sam@example.org'}))


def test_nobody_is_allowed_when_the_list_is_empty():
    with pytest.raises(Forbidden):
        auth.identity_from_claims(claims(), frozenset())


@pytest.mark.parametrize('value', ['/', '/p/x?tab=notes', '/tasks?status=open&project=a', '/import/abc', '/a/b#frag'])
def test_safe_next_keeps_local_paths(value):
    assert auth.safe_next(value) == value


@pytest.mark.parametrize('value', [
    '//evil.example', 'https://evil.example', 'http://evil.example/x', '/\\evil', '\\\\evil', '/a\nb', '/a\rb',
    '/a\x00b', '/a\tb', 'javascript:alert(1)', 'data:text/html,x', '', 'evil.example', 'x/y', '///evil',
    '/' + 'a' * 3000, None, 5, [], '/\x7f'])
def test_safe_next_refuses_everything_else(value):
    assert auth.safe_next(value) == '/'
