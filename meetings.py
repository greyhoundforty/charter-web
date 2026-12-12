"""Meetings imported from a daily file that a Power Automate flow writes to OneDrive, with no Flask dependency.

- parse_file: read and validate one ``meetings-YYYY-MM-DD.json`` file.
- MeetingStore: keep imported meetings and the user's project choices under ``data/.meetings/``.
- MeetingImporter: copy new meetings from the OneDrive folder on a schedule.
"""
import hashlib
import json
import logging
from datetime import date, datetime
from threading import Event, Lock, Thread

from errors import NotFound
from storage import JsonDoc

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


def suggest(meeting, projects, rules):
    """The project this meeting probably belongs to, or None. ``projects`` maps project id to name.

    First hit wins: the meeting's recurring series, then a keyword the user confirmed for a project, then a
    project name in the title. A rule that points at a project that no longer exists is ignored.
    """
    series = rules.get('series', {}).get(meeting.get('series') or '')
    if series in projects:
        return series
    title = meeting.get('title', '').casefold()
    for pid, words in rules.get('keywords', {}).items():
        if pid in projects and any(word in title for word in words):
            return pid
    for pid, name in projects.items():
        if name.casefold() in title:
            return pid
    return None


def by_day(items):
    """Meetings grouped by calendar day, each day in start order."""
    days = {}
    for item in sorted(items, key=lambda m: m['start']):
        days.setdefault(date.fromisoformat(item['day']), []).append(item)
    return days


class MeetingStore:
    """Imported meetings and the user's choices, in ``<data>/.meetings/``. The hidden folder is never a project."""

    def __init__(self, data_dir):
        self.folder = data_dir / '.meetings'

    def _doc(self):
        self.folder.mkdir(exist_ok=True)
        return JsonDoc(self.folder / 'meetings.json', default=dict(files={}, meetings={}))

    def all(self):
        return dict(self._doc().read()['meetings'])

    def import_folder(self, folder, log=default_log):
        """Add the meetings of every daily file not yet read at its current modification time.

        A meeting already stored is never changed, so a re-run flow cannot undo a choice. A file that cannot be
        read is logged and tried again only after it changes. Returns how many meetings were added.
        """
        try:
            files = sorted(f for f in folder.glob('meetings-*.json') if f.is_file() and not f.is_symlink())
        except OSError:
            return 0
        added = 0
        with self._doc().edit() as doc:
            for file in files:
                try:
                    stamp = file.stat().st_mtime_ns
                except OSError:
                    continue
                if doc['files'].get(file.name) == stamp:
                    continue
                doc['files'][file.name] = stamp
                try:
                    found = parse_file(file, log)
                except (ValueError, OSError) as exc:
                    log.warning('Skipping meetings file %s: %s', file.name, exc)
                    continue
                for item in found:
                    key = meeting_key(item['id'])
                    if key not in doc['meetings']:
                        doc['meetings'][key] = dict(item, project='', dismissed=False, task='', note='')
                        added += 1
        return added

    def _rules(self):
        self.folder.mkdir(exist_ok=True)
        return JsonDoc(self.folder / 'rules.json', default=dict(series={}, keywords={}))

    def _change(self, key, **fields):
        with self._doc().edit() as doc:
            if key not in doc['meetings']:
                raise NotFound()
            doc['meetings'][key].update(fields)
            return dict(doc['meetings'][key])

    def assign(self, key, project_id, keyword=''):
        """Put a meeting on a project and remember its series, and optionally a title keyword, for next time."""
        found = self._change(key, project=project_id, dismissed=False)
        word = keyword.strip().casefold()[:60]
        with self._rules().edit() as rules:
            if found.get('series'):
                rules['series'][found['series']] = project_id
            if word and word not in rules['keywords'].setdefault(project_id, []):
                rules['keywords'][project_id].append(word)

    def dismiss(self, key):
        self._change(key, dismissed=True)

    def link(self, key, task=None, note=None):
        """Record the task or note made from a meeting. Only the arguments given change."""
        fields = {name: value for name, value in (('task', task), ('note', note)) if value}
        self._change(key, **fields)

    def inbox(self, projects):
        """Meetings still to place, with the suggested project (or None) as ``suggestion``, oldest first."""
        rules = self._rules().read()
        waiting = [dict(m, key=k, suggestion=suggest(m, projects, rules)) for k, m in self.all().items()
                   if not m['dismissed'] and m['project'] not in projects]
        return sorted(waiting, key=lambda m: m['start'])

    def for_project(self, project_id):
        return [dict(m, key=k) for k, m in self.all().items() if m['project'] == project_id]


class MeetingImporter:
    """Copies new meetings from the OneDrive folder into the store: once on demand, and on a timer."""

    def __init__(self, store, folder, interval=300, logger=default_log):
        self.store = store
        self.folder = folder
        self.interval = interval
        self.log = logger
        self._stop = Event()
        self._start_lock = Lock()
        self._thread = None

    def import_once(self):
        """One import. Never raises: a broken folder or file is logged and the next run tries again."""
        try:
            return self.store.import_folder(self.folder, self.log)
        except Exception:
            self.log.exception('Meeting import failed')
            return 0

    def start(self):
        """Start the periodic thread. Idempotent, and safe to call again after stop()."""
        with self._start_lock:
            if self._thread is None:
                self._stop.clear()
                self._thread = Thread(target=self._loop, name='charter-meeting-import', daemon=True)
                self._thread.start()

    def stop(self, timeout=5):
        with self._start_lock:
            self._stop.set()
            thread, self._thread = self._thread, None
        if thread:
            thread.join(timeout)

    def _loop(self):
        while not self._stop.wait(self.interval):
            self.import_once()


def note_for(meeting):
    """The title and Markdown body of a note written from a meeting."""
    when = meeting['start'][11:16] + ('–' + meeting['end'][11:16] if meeting['end'] else '')
    lines = [f"**When:** {meeting['day']} {when}".rstrip()]
    if meeting['location']:
        lines.append(f"**Where:** {meeting['location']}")
    if meeting['attendees']:
        lines.append('**Attendees:** ' + ', '.join(meeting['attendees']))
    if meeting['body']:
        lines += ['', '## Agenda', '', meeting['body']]
    lines += ['', '## Notes', '']
    return f"{meeting['title'] or 'Meeting'} ({meeting['day']})", '\n'.join(lines)
