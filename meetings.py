"""Meetings imported from a daily file that a Power Automate flow writes to OneDrive, with no Flask dependency.

- parse_file: read and validate one ``meetings-YYYY-MM-DD.json`` file.
- MeetingStore: keep imported meetings and the user's project choices under ``data/.meetings/``.
- MeetingImporter: copy new meetings from the OneDrive folder on a schedule.
"""
import hashlib
import json
import logging
from datetime import datetime

default_log = logging.getLogger('charter.meetings')

VERSION = 1
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ATTENDEES = 50
LIMITS = dict(title=200, body=5000)
DEFAULT_LIMIT = 300


def meeting_key(outlook_id):
    """The internal id for a meeting: Outlook ids are long and contain URL-hostile characters."""
    return hashlib.sha256(outlook_id.encode()).hexdigest()[:32]


def _text(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ''


def _meeting(raw, log):
    """One cleaned meeting, or None when it has no usable id or start."""
    if not isinstance(raw, dict):
        log.warning('Skipping a meeting that is not an object')
        return None
    ident = _text(raw.get('id'), 1000)
    try:
        start = datetime.fromisoformat(_text(raw.get('start'), 40))
    except ValueError:
        start = None
    if not ident or start is None:
        log.warning('Skipping a meeting with no id or a bad start time')
        return None
    attendees = raw.get('attendees')
    attendees = [_text(a, DEFAULT_LIMIT) for a in attendees[:MAX_ATTENDEES]] if isinstance(attendees, list) else []
    clean = {key: _text(raw.get(key), LIMITS.get(key, DEFAULT_LIMIT))
             for key in ('series', 'title', 'start', 'end', 'location', 'organizer', 'body')}
    return dict(clean, id=ident, attendees=[a for a in attendees if a], day=start.date().isoformat())


def parse_file(path, log=default_log):
    """The meetings in one daily file. Raises ValueError when the file as a whole cannot be used."""
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError('file is too large')
    try:
        doc = json.loads(path.read_text(encoding='utf-8-sig'))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f'not valid JSON: {exc}') from exc
    if not isinstance(doc, dict) or doc.get('version') != VERSION:
        raise ValueError(f'unsupported file version (expected {VERSION})')
    if not isinstance(doc.get('meetings'), list):
        raise ValueError('"meetings" must be a list')
    return [m for m in (_meeting(raw, log) for raw in doc['meetings']) if m]
