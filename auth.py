"""Hosted mode: settings, and the checks on who signs in, with no Flask dependency."""
from collections.abc import Mapping
from dataclasses import dataclass

from errors import ConfigError

OIDC_SETTINGS = ('CHARTER_OIDC_DISCOVERY_URL', 'CHARTER_OIDC_CLIENT_ID', 'CHARTER_OIDC_CLIENT_SECRET')
REQUIRED = OIDC_SETTINGS + ('CHARTER_SECRET_KEY', 'CHARTER_ALLOWED_EMAILS')


@dataclass(frozen=True)
class HostedSettings:
    discovery_url: str
    client_id: str
    client_secret: str
    secret_key: str
    allowed_emails: frozenset


def hosted_settings_from_env(env: Mapping[str, str], *, meetings_dir) -> HostedSettings | None:
    """The hosted-mode settings, or None when hosted mode is off.

    Hosted mode is on only with ``CHARTER_REQUIRE_AUTH``, and then every setting is required: a forgotten variable
    stops the server instead of leaving it open. Sign-in settings without the switch are an error for the same reason,
    and hosted mode cannot be combined with the meetings import, which reads one person's OneDrive.
    """
    switch = (env.get('CHARTER_REQUIRE_AUTH') or '').strip().lower() in ('1', 'true', 'yes')
    values = {name: (env.get(name) or '').strip() for name in REQUIRED}
    if not switch:
        if any(values[name] for name in OIDC_SETTINGS):
            raise ConfigError('Sign-in settings are set but CHARTER_REQUIRE_AUTH is not. Set CHARTER_REQUIRE_AUTH=1 to '
                              'turn on hosted mode, or remove the CHARTER_OIDC_* settings.')
        return None
    emails = frozenset(e.strip().lower() for e in values['CHARTER_ALLOWED_EMAILS'].split(',') if e.strip())
    missing = [name for name in REQUIRED if not values[name] or (name == 'CHARTER_ALLOWED_EMAILS' and not emails)]
    if missing:
        raise ConfigError('Hosted mode (CHARTER_REQUIRE_AUTH) needs these settings too: ' + ', '.join(missing))
    if meetings_dir is not None:
        raise ConfigError('Hosted mode cannot be combined with CHARTER_MEETINGS_DIR: the meetings import reads one '
                          "person's OneDrive. Remove CHARTER_MEETINGS_DIR.")
    return HostedSettings(values['CHARTER_OIDC_DISCOVERY_URL'], values['CHARTER_OIDC_CLIENT_ID'],
                          values['CHARTER_OIDC_CLIENT_SECRET'], values['CHARTER_SECRET_KEY'], emails)
