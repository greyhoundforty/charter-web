import pytest

import auth
from app import Settings
from errors import ConfigError

FULL = {'CHARTER_REQUIRE_AUTH': '1',
        'CHARTER_OIDC_DISCOVERY_URL': 'https://appid.example.org/.well-known/openid-configuration',
        'CHARTER_OIDC_CLIENT_ID': 'client', 'CHARTER_OIDC_CLIENT_SECRET': 'secret', 'CHARTER_SECRET_KEY': 'k' * 32,
        'CHARTER_ALLOWED_EMAILS': 'sam@example.org'}


def read(env, meetings_dir=None):
    return auth.hosted_settings_from_env(env, meetings_dir=meetings_dir)


def test_off_by_default():
    assert read({}) is None


@pytest.mark.parametrize('switch', ['1', 'true', 'TRUE', 'yes', 'YES', ' Yes '])
def test_all_settings_turn_it_on(switch):
    hosted = read({**FULL, 'CHARTER_REQUIRE_AUTH': switch})
    assert hosted.client_id == 'client' and hosted.client_secret == 'secret' and hosted.secret_key == 'k' * 32
    assert hosted.discovery_url.startswith('https://appid.example.org') and hosted.allowed_emails == {'sam@example.org'}


@pytest.mark.parametrize('switch', ['', '0', 'false', 'no', 'off'])
def test_other_switch_values_mean_off(switch):
    assert read({'CHARTER_REQUIRE_AUTH': switch}) is None


def test_missing_settings_are_named():
    partial = {'CHARTER_REQUIRE_AUTH': '1', 'CHARTER_OIDC_DISCOVERY_URL': FULL['CHARTER_OIDC_DISCOVERY_URL']}
    with pytest.raises(ConfigError) as caught:
        read(partial)
    message = str(caught.value)
    for name in ('CHARTER_OIDC_CLIENT_ID', 'CHARTER_OIDC_CLIENT_SECRET', 'CHARTER_SECRET_KEY', 'CHARTER_ALLOWED_EMAILS'):
        assert name in message
    assert 'CHARTER_OIDC_DISCOVERY_URL' not in message


def test_the_switch_alone_is_not_enough():
    with pytest.raises(ConfigError, match='CHARTER_OIDC_DISCOVERY_URL'):
        read({'CHARTER_REQUIRE_AUTH': '1'})


def test_blank_values_count_as_missing():
    with pytest.raises(ConfigError, match='CHARTER_SECRET_KEY'):
        read({**FULL, 'CHARTER_SECRET_KEY': '   '})


@pytest.mark.parametrize('name', ['CHARTER_OIDC_DISCOVERY_URL', 'CHARTER_OIDC_CLIENT_ID', 'CHARTER_OIDC_CLIENT_SECRET'])
def test_oidc_settings_without_the_switch_are_an_error(name):
    with pytest.raises(ConfigError, match='CHARTER_REQUIRE_AUTH'):
        read({name: 'x'})
    with pytest.raises(ConfigError, match='CHARTER_REQUIRE_AUTH'):
        read({name: 'x', 'CHARTER_REQUIRE_AUTH': '0'})
    assert read({name: '   '}) is None                                     # a blank value is not "set"


def test_meetings_and_hosted_mode_conflict(tmp_path):
    with pytest.raises(ConfigError, match='CHARTER_MEETINGS_DIR'):
        read(FULL, meetings_dir=tmp_path)
    assert read({}, meetings_dir=tmp_path) is None                         # meetings alone is fine


def test_allowed_emails_are_normalised():
    hosted = read({**FULL, 'CHARTER_ALLOWED_EMAILS': ' Sam@Example.org , lee@EXAMPLE.org,, ,sam@example.org '})
    assert hosted.allowed_emails == frozenset({'sam@example.org', 'lee@example.org'})
    assert isinstance(hosted.allowed_emails, frozenset)


@pytest.mark.parametrize('value', ['', ' , ,', '   '])
def test_blank_allow_list_counts_as_missing(value):
    with pytest.raises(ConfigError, match='CHARTER_ALLOWED_EMAILS'):
        read({**FULL, 'CHARTER_ALLOWED_EMAILS': value})


def test_settings_from_env_wires_it(monkeypatch, tmp_path):
    for name in list(FULL) + ['CHARTER_MEETINGS_DIR']:
        monkeypatch.delenv(name, raising=False)
    assert Settings.from_env().hosted is None
    for name, value in FULL.items():
        monkeypatch.setenv(name, value)
    assert Settings.from_env().hosted.client_id == 'client'
    monkeypatch.setenv('CHARTER_MEETINGS_DIR', str(tmp_path))
    with pytest.raises(ConfigError):
        Settings.from_env()
