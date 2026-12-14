"""Importing projects from the macOS Charter app's JSON export, with no Flask dependency.

- load: read and validate an export file.
- map_project: turn one exported project into what this app stores.
- Stage: keep an uploaded file on disk between the preview and the confirmation.
"""
import json
import os
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from errors import NotFound, ValidationError
from meetings import plain_markdown
from notes import TITLE_LIMIT
from storage import lock
from urls import http_url

SUPPORTED_VERSION = '1'
MAX_PROJECTS = 500
MAX_ITEMS = 2000             # notes, tasks or meetings in one project
MAX_TOTAL_ITEMS = 100_000    # notes, tasks and meetings in one file, so a preview stays quick and small
MAX_TAGS = 50                # per project
MAX_WARNINGS = 50            # shown per project
NAME_LIMIT = 120
TASK_TITLE_LIMIT = 200
DESCRIPTION_LIMIT = 5000
NOTE_LIMIT = 200_000
DETAILS_TITLE = 'Imported from Charter for macOS'
TOKEN = re.compile(r'[0-9a-f]{32}')
STAGE_MAX_AGE = 24 * 3600     # seconds a staged upload is kept
EARLIEST, LATEST = datetime(1970, 1, 1, tzinfo=timezone.utc), datetime(2100, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
LINK_LABELS = (('iscOpportunityLink', 'IBM Sales Cloud'), ('gtmNavAccountLink', 'GTM Navigator'),
               ('oneDriveFolderLink', 'OneDrive folder'))


@dataclass(frozen=True)
class Bundle:
    exported: str
    projects: list


def load(data: bytes) -> Bundle:
    """The projects in an export file. Anything that is not a usable export is a ValidationError."""
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ValidationError('The file is not text (UTF-8), so it cannot be a Charter export.') from None
    try:
        doc = json.loads(text)
    except RecursionError:
        raise ValidationError('The file is nested too deeply to be a Charter export.') from None
    except ValueError:
        raise ValidationError('The file is not valid JSON.') from None
    if not isinstance(doc, dict):
        raise ValidationError('This does not look like a Charter for macOS export.')
    version = doc.get('exportVersion')
    if version != SUPPORTED_VERSION:
        raise ValidationError(f'This export has version {version!r}; only version "{SUPPORTED_VERSION}" is supported.')
    projects = doc.get('projects')
    if not isinstance(projects, list):
        raise ValidationError('The export has no list of projects.')
    if len(projects) > MAX_PROJECTS:
        raise ValidationError(f'The export has {len(projects)} projects; the limit is {MAX_PROJECTS}.')
    total = sum(len(v) for p in projects if isinstance(p, dict)
                for k in ('tasks', 'notes', 'engagements') if isinstance(v := p.get(k), list))
    if total > MAX_TOTAL_ITEMS:
        raise ValidationError(f'The export holds {total:,} notes, tasks and meetings in total; the limit is '
                              f'{MAX_TOTAL_ITEMS:,}. Export fewer projects at a time.')
    exported = doc.get('exportDate')
    return Bundle(exported=exported if isinstance(exported, str) else '',
                  projects=[p for p in projects if isinstance(p, dict)])


@dataclass
class ImportedProject:
    """One exported project, mapped to what this app stores. ``problems`` make it impossible to import."""

    index: int
    name: str = ''
    tags: list = field(default_factory=list)
    links: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)        # {'title', 'body', 'created'}
    tasks: list = field(default_factory=list)        # Beads JSONL rows: tasks first, then meetings
    meetings: int = 0                                # how many of ``tasks`` came from meetings
    details: str = ''                                # body of the details note, '' for none
    warnings: list = field(default_factory=list)
    problems: list = field(default_factory=list)

    @property
    def counts(self):
        return dict(notes=len(self.notes), tasks=len(self.tasks) - self.meetings, meetings=self.meetings)


def _text(value, limit=None):
    """A stripped non-empty string, else None."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    return (value[:limit] if limit else value) or None


def one(text):
    """``text`` on one line, so a line break in a field cannot start new Markdown."""
    return ' '.join(str(text).split())


def _list(value):
    return value if isinstance(value, list) else []


def _when(value):
    """A timezone-aware UTC datetime from an ISO 8601 string, or None when it is unusable or out of range."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    moment = moment.astimezone(timezone.utc)
    return moment if EARLIEST <= moment <= LATEST else None


def _stamp(moment):
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


class _Mapper:
    """Builds an ImportedProject, collecting warnings as it goes."""

    def __init__(self, raw, index, exported):
        self.raw = raw
        self.out = ImportedProject(index=index)
        self.exported = _when(exported)
        self.fallback = self.exported or datetime.now(timezone.utc).replace(microsecond=0)
        self.cancelled = []
        self.meeting_lines = []
        self.sections = {}
        self.suppressed = 0
        self.date_fallbacks = 0
        self.date_examples = []

    def warn(self, message):
        if len(self.out.warnings) < MAX_WARNINGS:
            self.out.warnings.append(message)
        else:
            self.suppressed += 1

    def date(self, value, what):
        """A UTC datetime for ``value``. An unusable one falls back to the export date; these are counted and
        reported once, not once each."""
        moment = _when(value)
        if moment is None:
            self.date_fallbacks += 1
            if len(self.date_examples) < 3:
                shown = f'{str(value)[:30]!r}' if value not in (None, '') else 'no date'
                self.date_examples.append(f'{what}: {shown}')
            return self.fallback
        return moment

    def close(self):
        """Add the grouped warnings and the note about warnings that were not shown."""
        if self.date_fallbacks:
            used = 'the export date' if self.exported else "today's date"
            plural = '' if self.date_fallbacks == 1 else 's'
            examples = '; '.join(self.date_examples)
            self.out.warnings.append(f'{self.date_fallbacks:,} date{plural} missing or unusable, so {used} was used '
                                     f'(for example {examples}).')
        if self.suppressed:
            self.out.warnings.append(f'{self.suppressed:,} more warnings were not shown.')

    def each(self, key, what):
        """The entries of a list field that are objects; others are skipped with a warning."""
        items = _list(self.raw.get(key))
        if len(items) > MAX_ITEMS:
            self.out.problems.append(f'The project has {len(items)} {what}; the limit is {MAX_ITEMS}.')
            return []
        usable = []
        for entry in items:
            if isinstance(entry, dict):
                usable.append(entry)
            else:
                self.warn(f'An entry in {what} was skipped because it is not an object.')
        return usable

    def run(self):
        out, raw = self.out, self.raw
        name = _text(raw.get('name'))
        if name is None:
            out.problems.append('The project has no name.')
            return out
        if len(name) > NAME_LIMIT:
            self.warn(f'The name was cut to {NAME_LIMIT} characters.')
        out.name = name[:NAME_LIMIT].rstrip()
        self.tags()
        self.links()
        self.notes()
        self.tasks()
        self.meetings()
        out.details = self.details()
        return out

    def tags(self):
        seen, bad, extra = {}, [], 0
        for tag in _list(self.raw.get('tags')):
            name = ' '.join(tag.split()).casefold() if isinstance(tag, str) else ''
            if not name or len(name) > 64:
                if len(bad) < 3:
                    bad.append(str(tag)[:30])
                else:
                    extra += 1
            elif name not in seen:
                if len(seen) < MAX_TAGS:
                    seen[name] = True
                else:
                    extra += 1
        if bad or extra:
            self.warn(f'{len(bad) + extra:,} tag(s) were skipped: empty, not text, longer than 64 characters, or over '
                      f'the limit of {MAX_TAGS} per project' + (f' (for example {bad!r})' if bad else '') + '.')
        self.out.tags = list(seen)

    def links(self):
        for key, label in LINK_LABELS:
            value = _text(self.raw.get(key))
            if value is None:
                continue
            try:
                self.out.links[label] = http_url(value, label)
            except ValidationError:
                self.warn(f'The {label} link was skipped because it is not a plain http or https address.')

    def notes(self):
        for entry in self.each('notes', 'notes'):
            title, content = _text(entry.get('title')), entry.get('content')
            content = content if isinstance(content, str) else ''
            if title is None and not content.strip():
                continue
            if len(content) > NOTE_LIMIT:
                self.warn(f'The note {(title or "Imported note")[:40]!r} was cut to {NOTE_LIMIT:,} characters.')
                content = content[:NOTE_LIMIT]
            if title and len(title) > TITLE_LIMIT:
                self.warn(f'A note title was cut to {TITLE_LIMIT} characters.')
            created = self.date(entry.get('createdAt'), f'Note {(title or "Imported note")[:40]!r}')
            self.out.notes.append(dict(title=(title or 'Imported note')[:TITLE_LIMIT], body=content,
                                       created=created.isoformat(timespec='microseconds')))

    def row(self, title, status, created, description=None, closed=None, due=None):
        row = dict(title=title[:TASK_TITLE_LIMIT], issue_type='task', priority=2, status=status,
                   created_at=_stamp(created))
        if description:
            row['description'] = description[:DESCRIPTION_LIMIT]
        if closed:
            row['closed_at'] = _stamp(closed)
        if due:
            row['due_at'] = _stamp(due)
        return row

    def tasks(self):
        for entry in self.each('tasks', 'tasks'):
            title = _text(entry.get('title'))
            if title is None:
                self.warn('A task without a title was skipped.')
                continue
            if len(title) > TASK_TITLE_LIMIT:
                self.warn(f'The task {title[:40]!r} was cut to {TASK_TITLE_LIMIT} characters.')
            created = self.date(entry.get('createdAt'), f'Task {title[:40]!r}')
            section = _text(entry.get('sectionName'), DESCRIPTION_LIMIT * 2)
            if section:
                self.sections.setdefault(section[:200], []).append(title)
            description = f'Section: {section}' if section else None
            if description and len(description) > DESCRIPTION_LIMIT:
                self.warn(f'The description of task {title[:40]!r} was cut to {DESCRIPTION_LIMIT} characters.')
            done = entry.get('isCompleted') is True
            closed = (_when(entry.get('completedAt')) or created) if done else None
            self.out.tasks.append(self.row(title, 'closed' if done else 'open', created, description, closed,
                                           _when(entry.get('dueDate'))))

    def meetings(self):
        for entry in self.each('engagements', 'meetings'):
            status = (_text(entry.get('status')) or 'held').lower()
            when = _when(entry.get('date'))
            summary = entry.get('summary') if isinstance(entry.get('summary'), str) else ''
            title = _text(entry.get('title')) or _text(summary.strip().split('\n')[0], 80) or 'Meeting'
            if when is None:
                self.warn(f'The meeting {title[:40]!r} was skipped because its date could not be used.')
                continue
            if status == 'cancelled':
                self.cancelled.append((when, title))
                continue
            kind = (_text(entry.get('kind')) or 'external').lower()
            names = [n for n in _list(entry.get('contactNames')) if isinstance(n, str) and n.strip()]
            lines = [summary.strip()] if summary.strip() else []
            lines.append(f'Kind: {kind.capitalize()}')
            if names:
                lines.append('Contacts: ' + ', '.join(names))
            description = '\n'.join(lines)
            if status == 'scheduled':
                row = self.row(title, 'open', min(when, self.fallback), description, due=when)
            else:
                row = self.row(title, 'closed', when, description, closed=when)
            self.out.tasks.append(row)
            self.out.meetings += 1
            self.meeting_lines.append((when, status, kind, title, summary, names))

    def details(self):
        raw, p = self.raw, plain_markdown
        lines = []
        deal = []
        for label, key in (('Stage', 'stage'), ('Account', 'accountName'), ('Opportunity ID', 'opportunityID')):
            if (value := _text(raw.get(key), 200)):
                deal.append(f'- **{label}:** {p(value)}')
        if isinstance(raw.get('isPOC'), bool):
            deal.append(f'- **Proof of concept:** {"yes" if raw["isPOC"] else "no"}')
        if raw.get('isStarred') is True:
            deal.append('- **Starred:** yes')
        cents = raw.get('estimatedValueCents')
        if isinstance(cents, int) and not isinstance(cents, bool):
            dollars = cents / 100
            shown = f'{dollars:,.0f}' if cents % 100 == 0 else f'{dollars:,.2f}'
            deal.append(f'- **Estimated value:** ${shown}')
        close = _when(raw.get('targetCloseDate'))
        if close:
            deal.append(f'- **Target close date:** {close.date().isoformat()}')
        if deal:
            lines += ['## Deal', *deal, '']
        contacts = []
        for c in _list(raw.get('contacts')):
            if isinstance(c, dict) and (name := _text(c.get('name'), 200)):
                parts = [p(name)] + [p(v) for v in (_text(c.get('title'), 200), _text(c.get('email'), 200)) if v]
                kind = _text(c.get('type'), 40)
                contacts.append('- ' + ' — '.join(parts) + (f' ({p(kind)})' if kind else ''))
        if contacts:
            lines += ['## Contacts', *contacts, '']
        if self.meeting_lines:
            lines += ['## Meetings']
            for when, status, kind, title, summary, names in sorted(self.meeting_lines, key=lambda m: m[0]):
                label = 'scheduled' if status == 'scheduled' else 'held'
                line = f'- {when.date().isoformat()} ({label}, {p(one(kind)[:20])}): {p(one(title))}'
                if summary.strip():
                    line += f' — {p(one(summary)[:500])}'
                if names:
                    line += f' — contacts: {p(one(", ".join(names))[:300])}'
                lines.append(line)
            lines.append('')
        if self.sections:
            lines += ['## Task sections']
            for section, titles in list(self.sections.items())[:100]:
                more = f' and {len(titles) - 50} more' if len(titles) > 50 else ''
                lines.append(f'- {p(one(section))}: {p(one("; ".join(titles[:50])))}{more}')
            lines.append('')
        checkpoints = []
        for c in _list(raw.get('checkpoints')):
            if isinstance(c, dict) and (title := _text(c.get('title'), 200)):
                stage = _text(c.get('stage'), 60)
                box = 'x' if c.get('isCompleted') is True else ' '
                checkpoints.append(f'- [{box}] {p(title)}' + (f' ({p(stage)})' if stage else ''))
        if checkpoints:
            lines += ['## Checkpoints', *checkpoints, '']
        playbooks = []
        for b in _list(raw.get('appliedPlaybooks')):
            if isinstance(b, dict) and (motion := _text(b.get('motionID'), 100)):
                modules = ', '.join(p(m) for m in _list(b.get('moduleIDs')) if isinstance(m, str) and m.strip())
                applied = _when(b.get('appliedAt'))
                playbooks.append(f'- {p(motion)}' + (f' (modules: {modules})' if modules else '')
                                 + (f', applied {applied.date().isoformat()}' if applied else ''))
        if playbooks:
            lines += ['## Applied playbooks', *playbooks, '']
        if self.cancelled:
            lines += ['## Cancelled meetings (not imported)',
                      *(f'- {when.date().isoformat()}: {p(title)}' for when, title in sorted(self.cancelled)), '']
        if not lines:
            return ''
        if self.exported:
            lines = [f'Exported from Charter for macOS on {self.exported.date().isoformat()}.', '', *lines]
        return '\n'.join(lines).rstrip() + '\n'


def map_project(raw: dict, index: int, exported: str) -> ImportedProject:
    """Map one exported project. A defect that can be worked around is a warning; one that cannot is a problem."""
    mapper = _Mapper(raw, index, exported)
    try:
        mapper.run()
        mapper.close()
        return mapper.out
    except Exception as exc:        # a malformed project must never stop the preview of the others
        mapper.out.problems.append(f'The project could not be read: {type(exc).__name__}.')
        return mapper.out


class Stage:
    """Uploaded export files kept on disk between the preview and the confirmation, found by a random token.

    Files live in ``<root>/.imports/``, private to the user, and are forgotten after 24 hours.
    """

    def __init__(self, root: Path):
        self.folder = Path(root) / '.imports'

    def _file(self, token, suffix='.json'):
        if not isinstance(token, str) or TOKEN.fullmatch(token) is None:
            raise NotFound()
        return self.folder / f'{token}{suffix}'

    def _write(self, path, data: bytes):
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=self.folder, prefix='.tmp-', delete=False) as temp:
            temp.write(data)
        os.chmod(temp.name, 0o600)
        os.replace(temp.name, path)

    def save(self, data: bytes) -> str:
        token = uuid4().hex
        self._write(self._file(token), data)
        return token

    def load(self, token) -> tuple[bytes, list]:
        """The staged file and the indexes already imported from it. Unknown, malformed or expired is NotFound."""
        path = self._file(token)
        try:
            if time.time() - path.stat().st_mtime > STAGE_MAX_AGE:
                self.delete(token)
                raise NotFound()
            data = path.read_bytes()
        except FileNotFoundError:
            raise NotFound() from None
        try:
            done = json.loads(self._file(token, '.done').read_text())
        except (FileNotFoundError, ValueError):
            done = []
        return data, sorted({i for i in done if isinstance(i, int)}) if isinstance(done, list) else []

    def mark_done(self, token, indexes) -> None:
        """Record imported indexes. Unlike ``load`` this never expires the upload: it is called while a run is
        under way, and a run must be able to finish what it started."""
        if not self._file(token).exists():
            raise NotFound()
        try:
            done = json.loads(self._file(token, '.done').read_text())
        except (FileNotFoundError, ValueError):
            done = []
        done = [i for i in done if isinstance(i, int)] if isinstance(done, list) else []
        self._write(self._file(token, '.done'), json.dumps(sorted(set(done) | set(indexes))).encode())

    @contextmanager
    def exclusive(self, token):
        """Hold a lock for this upload, so two requests (a double click, a second tab) cannot import it at once."""
        if not self._file(token).exists():
            raise NotFound()
        with lock(self.folder, f'{token}.lock'):
            yield

    def delete(self, token) -> None:
        try:
            for suffix in ('.json', '.done', '.lock'):
                self._file(token, suffix).unlink(missing_ok=True)
        except NotFound:
            pass

    def sweep(self, now=None) -> int:
        """Remove staged files older than 24 hours. Returns how many uploads were removed."""
        now = time.time() if now is None else now
        removed = set()
        if self.folder.is_dir():
            for path in self.folder.iterdir():
                token = path.name.split('.')[0]
                if now - path.stat().st_mtime <= STAGE_MAX_AGE:
                    continue
                if TOKEN.fullmatch(token):
                    removed.add(token)
                elif path.name.startswith('.tmp-'):
                    path.unlink(missing_ok=True)       # a write that was cut short
        for token in removed:
            self.delete(token)
        return len(removed)


@dataclass
class Result:
    """What happened to one project when it was imported."""

    index: int
    name: str
    pid: str | None = None
    notes: int = 0
    tasks: int = 0
    warnings: list = field(default_factory=list)
    error: str | None = None
