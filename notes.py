"""Project notes, with no Flask dependency.

A note is ``notes/<id>.md``: a JSON header inside an HTML comment, a blank line, then the Markdown body.
The header holds ``title``, ``created`` and ``updated``. Other header keys are kept as they are when a note is edited.
"""
import json
import logging
import re
from uuid import uuid4

from errors import Conflict, NotFound, StorageError, ValidationError
from ids import is_hex32
from storage import atomic_write, lock, now

log = logging.getLogger('charter.notes')
TITLE_LIMIT = 200
_DATE = re.compile(r'\d{4}-\d{2}-\d{2}')
# What a damaged note file can raise. RecursionError is a deeply nested header; MemoryError is deliberately not here.
UNREADABLE = (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError)
_GT = chr(92) + 'u003e'          # the JSON escape for ">", so a title cannot end the HTML comment early


def format_note(meta, body):
    header = json.dumps(meta).replace('-->', '--' + _GT)
    return f'<!-- {header} -->\n\n{body}'


def parse_note(text):
    header, body = text.split('\n\n', 1)
    return json.loads(header.removeprefix('<!-- ').removesuffix(' -->')), body


def clean_title(value):
    title = (value or '').strip()
    if not title or len(title) > TITLE_LIMIT:
        raise ValidationError(f'Enter a title between 1 and {TITLE_LIMIT} characters.')
    return title


def read_note(path):
    meta, body = parse_note(path.read_text())
    if not isinstance(meta, dict):
        raise ValueError('the note header is not a JSON object')
    note = {**meta, 'body': body, 'id': path.stem}
    for key in ('created', 'updated'):
        if not isinstance(note.get(key, ''), str):
            note[key] = ''              # a hand-edited number or list counts as missing, so sorting and saving work
    return note


def load_note(path):
    """read_note, but a damaged file is a StorageError with a message people can act on."""
    try:
        return read_note(path)
    except UNREADABLE as exc:
        log.warning('Unreadable note %s: %s', path.name, exc)
        raise StorageError(f'The note file {path.name} could not be read. Repair or remove it in the project\'s '
                           f'notes folder.') from exc


def sort_stamp(note):
    """The note's last-updated time for ordering. Anything that is not a date sorts as oldest, never first."""
    stamp = note.get('updated')
    return stamp if isinstance(stamp, str) and _DATE.match(stamp) else ''


def unreadable_placeholder(path):
    return dict(id=path.stem, title='Unreadable note', unreadable=True, file=path.name, body='', created='', updated='')


class NoteRepo:
    def _folder(self, project):
        return project / 'notes'

    def _file(self, project, nid):
        target = self._folder(project) / f'{nid}.md'
        if not is_hex32(nid) or not target.is_file() or target.is_symlink():
            raise NotFound()
        return target

    def read(self, project, nid):
        return load_note(self._file(project, nid))

    def list(self, project):
        """All notes, most recently updated first. A file that cannot be read is listed as a placeholder, last."""
        notes = []
        for file in self._folder(project).glob('*.md'):
            if file.is_symlink():
                continue
            try:
                notes.append(read_note(file))
            except UNREADABLE as exc:
                log.warning('Unreadable note %s: %s', file.name, exc)
                notes.append(unreadable_placeholder(file))
        return sorted(notes, key=sort_stamp, reverse=True)

    def create(self, project, title, body, created=None):
        """Add a note. ``created`` (an ISO timestamp) keeps an imported note's original date."""
        title = clean_title(title)
        stamp = created or now()
        nid = uuid4().hex
        meta = dict(title=title, created=stamp, updated=stamp)
        with lock(project):
            atomic_write(self._folder(project) / f'{nid}.md', format_note(meta, (body or '').replace('\r\n', '\n')))
        return nid

    def update(self, project, nid, title, body, expected_version):
        """Save an edit. Header fields other than title and updated are kept."""
        target = self._file(project, nid)
        with lock(project):
            note = load_note(target)
            if (expected_version or '') != (note.get('updated') or ''):
                raise Conflict('This note changed while you were editing. Reopen it to see the latest version.')
            meta = {k: v for k, v in note.items() if k not in ('body', 'id')}
            meta.update(title=clean_title(title), updated=now())
            atomic_write(target, format_note(meta, (body or '').replace('\r\n', '\n')))
