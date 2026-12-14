"""Hosted mode: settings, and the checks on who signs in, with no Flask dependency."""
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

from errors import ConfigError, Forbidden
from workspaces import user_id

OIDC_SETTINGS = ('CHARTER_OIDC_DISCOVERY_URL', 'CHARTER_OIDC_CLIENT_ID', 'CHARTER_OIDC_CLIENT_SECRET')
REQUIRED = OIDC_SETTINGS + ('CHARTER_SECRET_KEY', 'CHARTER_ALLOWED_EMAILS')


@dataclass(frozen=True)
class HostedSettings:
    discovery_url: str
    client_id: str
    client_secret: str
    secret_key: str
    allowed_emails: frozenset


SWITCH_ON = ('1', 'true', 'yes', 'on')
SWITCH_OFF = ('', '0', 'false', 'no', 'off')
KNOWN = frozenset(REQUIRED) | {'CHARTER_REQUIRE_AUTH'}
MIN_KEY_LENGTH = 32
SESSION_HOURS = 12


def hosted_settings_from_env(env: Mapping[str, str], *, meetings_dir) -> HostedSettings | None:
    """The hosted-mode settings, or None when hosted mode is off.

    Hosted mode is on only with ``CHARTER_REQUIRE_AUTH``, and then every setting is required: a forgotten variable
    stops the server instead of leaving it open. The same goes for anything that could leave it open by accident: a
    switch value that is not understood, a misspelt setting name, or hosted-mode settings without the switch.
    Hosted mode cannot be combined with the meetings import, which reads one person's OneDrive.
    """
    for name in env:
        if name.upper().startswith(('CHARTER_REQUIRE', 'CHARTER_OIDC')) and name not in KNOWN:
            raise ConfigError(f'{name} is not a Charter setting (misspelt?). The hosted-mode settings are: '
                              + ', '.join(sorted(KNOWN)))
    raw = (env.get('CHARTER_REQUIRE_AUTH') or '').strip().lower()
    if raw not in SWITCH_ON + SWITCH_OFF:
        raise ConfigError(f'CHARTER_REQUIRE_AUTH is {raw!r}, which is not understood. Use 1 to turn hosted mode on, '
                          'or 0 (or leave it out) to turn it off.')
    values = {name: (env.get(name) or '').strip() for name in REQUIRED}
    if raw in SWITCH_OFF:
        present = [name for name in REQUIRED if values[name]]
        if present:
            raise ConfigError('Hosted-mode settings are set (' + ', '.join(present) + ') but CHARTER_REQUIRE_AUTH is '
                              'not. Set CHARTER_REQUIRE_AUTH=1 to turn on hosted mode, or remove them.')
        return None
    emails = frozenset(e.strip().lower() for e in values['CHARTER_ALLOWED_EMAILS'].split(',') if e.strip())
    missing = [name for name in REQUIRED if not values[name] or (name == 'CHARTER_ALLOWED_EMAILS' and not emails)]
    if missing:
        raise ConfigError('Hosted mode (CHARTER_REQUIRE_AUTH) needs these settings too: ' + ', '.join(missing))
    if len(values['CHARTER_SECRET_KEY']) < MIN_KEY_LENGTH:
        raise ConfigError(f'CHARTER_SECRET_KEY is too short to sign sessions safely: use at least {MIN_KEY_LENGTH} '
                          'characters, for example the output of: openssl rand -hex 32')
    if meetings_dir is not None:
        raise ConfigError('Hosted mode cannot be combined with CHARTER_MEETINGS_DIR: the meetings import reads one '
                          "person's OneDrive. Remove CHARTER_MEETINGS_DIR.")
    return HostedSettings(values['CHARTER_OIDC_DISCOVERY_URL'], values['CHARTER_OIDC_CLIENT_ID'],
                          values['CHARTER_OIDC_CLIENT_SECRET'], values['CHARTER_SECRET_KEY'], emails)


REFUSED = 'Your account is not on the access list for this Charter.'
NEXT_LIMIT = 2000


@dataclass(frozen=True)
class Identity:
    uid: str
    email: str
    name: str


def identity_from_claims(claims, allowed: frozenset) -> Identity:
    """Who a verified sign-in is, if they are allowed in. Every refusal gives the same message, so it does not say
    whether an address exists or why it was turned away."""
    if not isinstance(claims, Mapping):
        raise Forbidden(REFUSED)
    sub, email = claims.get('sub'), claims.get('email')
    if not isinstance(sub, str) or not sub or not isinstance(email, str):
        raise Forbidden(REFUSED)
    if not email.isascii():                   # look-alike and compatibility characters must never match an ASCII entry
        raise Forbidden(REFUSED)
    email = email.strip().lower()
    verified = claims.get('email_verified')
    # A provider that says nothing about verification is trusted (see docs/hosted.md); one that says anything but
    # "true" is not.
    said_true = verified is True or (isinstance(verified, str) and verified.strip().lower() == 'true')
    if verified is not None and not said_true:
        raise Forbidden(REFUSED)
    if email not in allowed:
        raise Forbidden(REFUSED)
    name = claims.get('name')
    shown = name.strip() if isinstance(name, str) and name.strip() else email
    return Identity(uid=user_id(sub), email=email, name=shown)


def safe_next(value) -> str:
    """``value`` if it is a path on this site, else ``/``: the place to go after signing in must never be elsewhere."""
    if not isinstance(value, str) or not value.startswith('/') or value.startswith('//') or len(value) > NEXT_LIMIT:
        return '/'
    if '\\' in value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        return '/'
    parts = urlsplit(value)
    return value if not parts.scheme and not parts.netloc else '/'


class OIDCClient(Protocol):
    """The provider side of signing in. ``start`` redirects the person to the provider (state, nonce and PKCE are
    handled inside); ``finish`` checks what came back and returns the verified user claims."""

    def start(self, redirect_uri: str): ...

    def finish(self) -> Mapping: ...


class AuthlibOIDC:
    """Signing in through Authlib's Flask client, against any OpenID Connect provider (IBM Cloud App ID).

    The provider's endpoints come from its discovery document, fetched on first use. State, nonce and PKCE are
    handled by Authlib, which also checks the ID token's signature, issuer, audience and nonce.
    """

    def __init__(self, app, settings: HostedSettings):
        from authlib.integrations.flask_client import OAuth  # imported here so this module loads without Flask
        self.client = OAuth(app).register(
            'appid', client_id=settings.client_id, client_secret=settings.client_secret,
            server_metadata_url=settings.discovery_url,
            client_kwargs={'scope': 'openid email profile', 'code_challenge_method': 'S256'})

    def start(self, redirect_uri: str):
        return self.client.authorize_redirect(redirect_uri)

    def finish(self) -> Mapping:
        token = self.client.authorize_access_token()
        claims = token.get('userinfo')                           # the ID token's claims, checked by Authlib
        if not claims:
            raise ValueError('The provider returned no ID token, so who signed in cannot be checked.')
        claims = dict(claims)
        if not claims.get('email'):                              # some providers keep the e-mail out of the ID token
            extra = self.client.userinfo(token=token)
            if extra.get('sub') != claims.get('sub'):
                raise ValueError('The provider\'s user information is for a different person than the ID token.')
            for key in ('email', 'name', 'email_verified'):       # fill gaps only: never overrule the ID token
                if key in extra and key not in claims:
                    claims[key] = extra[key]
        return claims
