"""Address checks with no Flask dependency."""
from urllib.parse import urlsplit

from errors import ValidationError


def http_url(value, label):
    """``value`` if it is a plain http or https address, else a ValidationError naming ``label``."""
    try:
        parsed = urlsplit(value)
        valid = parsed.scheme in ('http', 'https') and parsed.hostname
    except ValueError:
        valid = False
    if not valid or any(c.isspace() or ord(c) < 32 or c == chr(92) for c in value):
        raise ValidationError(f'Enter a full HTTP or HTTPS address for {label}.')
    return value
