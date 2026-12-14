"""Meetings imported from a daily file that a Power Automate flow writes to OneDrive, with no Flask dependency.

- parse_file: read and validate one ``meetings-YYYY-MM-DD.json`` file.
- MeetingStore: keep imported meetings and the user's project choices under ``data/.meetings/``.
- MeetingImporter: copy new meetings from the OneDrive folder on a schedule.
"""
import hashlib
import json
import logging
import re
from datetime import date, datetime
from threading import Event, Lock, Thread
from zoneinfo import ZoneInfo

from errors import NotFound
from storage import JsonDoc

default_log = logging.getLogger('charter.meetings')

VERSION = 1
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ATTENDEES = 50
LIMITS = dict(title=200, body=5000)
DEFAULT_LIMIT = 300
MIN_WORD = 3          # shorter keywords and project names match too much to be useful
SCHEDULE_FIELDS = ('series', 'title', 'start', 'end', 'day', 'location', 'organizer', 'attendees', 'body')


def meeting_key(outlook_id):
    """The internal id for a meeting: Outlook ids are long and contain URL-hostile characters."""
    return hashlib.sha256(outlook_id.encode()).hexdigest()[:32]


def _text(value, limit):
    if not isinstance(value, str):
        return ''
    return value.encode('utf-8', 'replace').decode('utf-8').strip()[:limit]   # a lone surrogate cannot be stored


def _when(value, zone):
    """A local wall-clock datetime from ``value``, or None. A time with a UTC offset is moved into ``zone``."""
    try:
        when = datetime.fromisoformat(_text(value, 40))
    except ValueError:
        return None
    if when.tzinfo is not None:
        when = (when.astimezone(zone) if zone else when).replace(tzinfo=None)
    return when


def _attendees(value):
    if isinstance(value, str):
        value = value.split(';')                       # the Outlook connector gives one ';'-separated string
    if not isinstance(value, list):
        return []
    return [a for a in (_text(a, DEFAULT_LIMIT) for a in value[:MAX_ATTENDEES]) if a]


def _meeting(raw, log, zone=None):
    """One cleaned meeting, or None when it has no usable id or start."""
    if not isinstance(raw, dict):
        log.warning('Skipping a meeting that is not an object')
        return None
    if raw.get('isCancelled') is True:
        return None
    ident = _text(raw.get('id'), 1000)
    start = _when(raw.get('start'), zone)
    if not ident or start is None:
        log.warning('Skipping a meeting with no id or a bad start time')
        return None
    end = _when(raw.get('end'), zone)
    clean = {key: _text(raw.get(key), LIMITS.get(key, DEFAULT_LIMIT))
             for key in ('series', 'title', 'location', 'organizer', 'body')}
    return dict(clean, id=ident, attendees=_attendees(raw.get('attendees')), start=start.isoformat(),
                end=end.isoformat() if end else '', day=start.date().isoformat())


def parse_file(path, log=default_log):
    """The meetings in one daily file. Raises ValueError when the file as a whole cannot be used."""
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError('file is too large')
    try:
        doc = json.loads(path.read_text(encoding='utf-8-sig'))
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as exc:
        raise ValueError(f'not valid JSON: {exc}') from exc
    if not isinstance(doc, dict) or doc.get('version') != VERSION:
        raise ValueError(f'unsupported file version (expected {VERSION})')
    if not isinstance(doc.get('meetings'), list):
        raise ValueError('"meetings" must be a list')
    try:
        zone = ZoneInfo(doc.get('timezone'))
    except (ValueError, TypeError, KeyError, OSError):    # ZoneInfoNotFoundError is a KeyError
        zone = None
    return [m for m in (_meeting(raw, log, zone) for raw in doc['meetings']) if m]


def _has_word(text, word):
    """Whether ``word`` is in ``text`` as a whole word (so 'ai' is not found in 'maintenance')."""
    return len(word) >= MIN_WORD and re.search(r'(?<!\w)' + re.escape(word) + r'(?!\w)', text) is not None


def _domain_words(attendees):
    return {label for a in attendees for domain in re.findall(r'@([\w.-]+)', a.casefold())
            for label in domain.split('.')}


def suggest(meeting, projects, rules):
    """The project this meeting probably belongs to, or None. ``projects`` maps project id to name.

    First hit wins: the meeting's recurring series, then a keyword the user confirmed for a project, then the
    project's name in the title, then the first word of a project's name, found as a whole word in the title or
    as a part of an attendee's e-mail domain (``finwebtech`` for ``FinWebTech-Renewal``, or ``acme`` for
    ``sam@acme.com``). A first word that two projects share is never suggested. Matches are whole words of at
    least three characters. A rule that points at a project that no longer exists is ignored.
    """
    series = rules.get('series', {}).get(meeting.get('series') or '')
    if series in projects:
        return series
    title = meeting.get('title', '').casefold()
    for pid, words in rules.get('keywords', {}).items():
        if pid in projects and any(_has_word(title, word) for word in words):
            return pid
    for pid, name in projects.items():
        if _has_word(title, name.casefold()):
            return pid
    firsts = {}
    for pid, name in projects.items():
        words = re.findall(r'\w+', name.casefold())
        if words and len(words[0]) >= MIN_WORD:
            firsts.setdefault(words[0], []).append(pid)
    domains = _domain_words(meeting.get('attendees', []))
    for word, pids in firsts.items():
        if len(pids) == 1 and (_has_word(title, word) or word in domains):    # a shared first word is ambiguous
            return pids[0]
    return None


TITLE_PREFIX = re.compile(r'^\s*(?:\[[^\]]*\]\s*|(?:re|fwd?|fw)\s*:\s*)+', re.IGNORECASE)
TITLE_BREAK = re.compile(r':\s|\s[-–—|]\s|\swith\s', re.IGNORECASE)
GENERIC_WORDS = frozenset(
    'a and call catch catchup check checkin demo discussion follow in intro kickoff meeting point review session '
    'standup sync the touch touchpoint up weekly'.split())


def guess_project_name(title):
    """A starting point for a new project's name, for the user to edit.

    The title loses "[EXTERNAL]" and "Re:" prefixes and is cut at the first break: a colon followed by a space, a
    dash or bar with spaces around it, or the word "with". After a generic start ("Meeting with Acme") the name is
    what follows "with" instead.
    """
    text = ' '.join(TITLE_PREFIX.sub('', title or '').split())
    found = TITLE_BREAK.search(text)
    if not found:
        return text[:60].rstrip()
    head, tail = text[:found.start()], text[found.end():]
    if found.group().strip().casefold() == 'with' and tail and set(head.casefold().split()) <= GENERIC_WORDS:
        found = TITLE_BREAK.search(tail)
        head = tail[:found.start()] if found else tail
    return head[:60].rstrip()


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

        A meeting already stored has its schedule refreshed (a moved meeting moves), but never its project,
        dismissal, task or note. A file with bad content is logged and read again only after it changes; one that
        cannot be read at all is retried on the next run. Returns how many meetings were added.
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
                try:
                    found = [(meeting_key(item['id']), item) for item in parse_file(file, log)]
                except OSError as exc:       # for example a OneDrive file that has not downloaded yet: try again
                    log.warning('Could not read meetings file %s: %s', file.name, exc)
                    continue
                except Exception as exc:     # a bad file must never stop the others; retried only once it changes
                    log.warning('Skipping meetings file %s: %s', file.name, exc)
                    doc['files'][file.name] = stamp
                    continue
                doc['files'][file.name] = stamp
                for key, item in found:
                    stored = doc['meetings'].get(key)
                    if stored is None:
                        doc['meetings'][key] = dict(item, project='', dismissed=False, task='', note='')
                        added += 1
                    else:
                        stored.update({f: item[f] for f in SCHEDULE_FIELDS})     # the user's choices are kept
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
        """Put a meeting on a project and remember its series, and optionally a title keyword, for next time.

        Moving a meeting to a different project forgets the task and note made for the old one. The two documents
        share one lock file, so they are edited one after the other, never nested.
        """
        with self._doc().edit() as doc:
            if key not in doc['meetings']:
                raise NotFound()
            found = doc['meetings'][key]
            if found['project'] != project_id:
                found.update(task='', note='')
            found.update(project=project_id, dismissed=False)
            series = found.get('series')
        word = keyword.strip().casefold()[:60]
        word = word if len(word) >= MIN_WORD else ''
        with self._rules().edit() as rules:
            if series:
                rules['series'][series] = project_id
            if word and word not in rules['keywords'].setdefault(project_id, []):
                rules['keywords'][project_id].append(word)

    def unassign(self, key):
        """Take a meeting off its project and back to the Inbox, forgetting its task and note links."""
        self._change(key, project='', dismissed=False, task='', note='')

    def dismiss_all(self, projects):
        """Dismiss every meeting in the Inbox (not those on a project). Returns how many."""
        with self._doc().edit() as doc:
            waiting = [m for m in doc['meetings'].values() if not m['dismissed'] and m['project'] not in projects]
            for found in waiting:
                found['dismissed'] = True
        return len(waiting)

    def restore(self, key):
        self._change(key, dismissed=False)

    def dismiss(self, key):
        self._change(key, dismissed=True)

    def link(self, key, task=None, note=None):
        """Record the task or note made from a meeting. Only the arguments given change."""
        fields = {name: value for name, value in (('task', task), ('note', note)) if value}
        self._change(key, **fields)

    def inbox(self, projects):
        """Meetings still to place, newest first, with the suggested project (or None) as ``suggestion``."""
        rules = self._rules().read()
        waiting = [dict(m, key=k, suggestion=suggest(m, projects, rules)) for k, m in self.all().items()
                   if not m['dismissed'] and m['project'] not in projects]
        return sorted(waiting, key=lambda m: m['start'], reverse=True)

    def dismissed(self):
        return sorted((dict(m, key=k) for k, m in self.all().items() if m['dismissed'] and not m['project']),
                      key=lambda m: m['start'])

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


MARKDOWN_SPECIAL = re.compile(r'([\\`*_\[\]<>!()#|~])')
NOTE_TITLE_ROOM = 200 - len(' (2026-12-14)')


def plain_markdown(text):
    """Text for a Markdown line with every Markdown character escaped, so a sender cannot add links or images."""
    return MARKDOWN_SPECIAL.sub(r'\\\1', text)


def note_for(meeting):
    """The title and Markdown body of a note written from a meeting.

    The agenda comes from whoever sent the invite, so it goes in a code fence (longer than any run of backticks
    in it) and is never rendered as Markdown. That keeps remote images from loading when the note is opened.
    """
    when = meeting['start'][11:16] + ('–' + meeting['end'][11:16] if meeting['end'] else '')
    lines = [f"**When:** {meeting['day']} {when}".rstrip()]
    if meeting['location']:
        lines.append(f"**Where:** {plain_markdown(meeting['location'])}")
    if meeting['attendees']:
        lines.append('**Attendees:** ' + ', '.join(plain_markdown(a) for a in meeting['attendees']))
    if meeting['body']:
        longest = max((len(run) for run in re.findall('`+', meeting['body'])), default=0)
        fence = '`' * max(3, longest + 1)
        lines += ['', '## Agenda', '', fence, meeting['body'], fence]
    lines += ['', '## Notes', '']
    title = (meeting['title'] or 'Meeting')[:NOTE_TITLE_ROOM]
    return f"{title} ({meeting['day']})", '\n'.join(lines)
