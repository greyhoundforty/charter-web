"""Helpers shared by the blueprints: form parsing, project lookup, and access to the app's services."""
from urllib.parse import urlsplit

from flask import current_app, request

from errors import NotFound, ValidationError
from ids import is_slug
from storage import read_json


def root():
    return current_app.config['CHARTER'].data_dir


def field(key, limit):
    value = request.form.get(key, '').strip()
    if not value or len(value) > limit:
        raise ValidationError(f'Enter a {key} between 1 and {limit} characters.')
    return value


def project_paths(data_dir):
    return [p for p in data_dir.iterdir() if not p.name.startswith('.') and not p.is_symlink()
            and (p / 'project.json').is_file()]


def project_dir(pid):
    path = root() / pid
    if not is_slug(pid) or path.is_symlink() or not (path / 'project.json').is_file():
        raise NotFound()
    return path


def summary(path):
    return dict(id=path.name, **read_json(path / 'project.json'), links=read_json(path / 'links.json'))


def http_url(value, label):
    try:
        parsed = urlsplit(value)
        valid = parsed.scheme in ('http', 'https') and parsed.hostname
    except ValueError:
        valid = False
    if not valid or any(c.isspace() or ord(c) < 32 or c == chr(92) for c in value):
        raise ValidationError(f'Enter a full HTTP or HTTPS address for {label}.')
    return value


def issue_tracker():
    return current_app.extensions['charter'].tracker


def issue_syncer():
    return current_app.extensions['charter'].syncer


def issue_snapshots():
    return issue_syncer().snapshots


def note_repo():
    return current_app.extensions['charter'].notes


def meeting_store():
    """The meetings store, or None when CHARTER_MEETINGS_DIR is not set (the feature is off)."""
    return current_app.extensions['charter'].meetings
