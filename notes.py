"""Project notes, with no Flask dependency.

A note is ``notes/<id>.md``: a JSON header inside an HTML comment, a blank line, then the Markdown body.
The header holds ``title``, ``created`` and ``updated``. Other header keys are kept as they are when a note is edited.
"""
import json
from uuid import uuid4

from errors import Conflict, NotFound, ValidationError
from ids import is_hex32
from storage import atomic_write, lock, now

TITLE_LIMIT = 200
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
    return {**meta, 'body': body, 'id': path.stem}


class NoteRepo:
    def _folder(self, project):
        return project / 'notes'

    def _file(self, project, nid):
        target = self._folder(project) / f'{nid}.md'
        if not is_hex32(nid) or not target.is_file() or target.is_symlink():
            raise NotFound()
        return target

    def read(self, project, nid):
        return read_note(self._file(project, nid))

    def list(self, project):
        """All notes, most recently updated first."""
        notes = (read_note(f) for f in self._folder(project).glob('*.md') if not f.is_symlink())
        return sorted(notes, key=lambda n: n.get('updated', ''), reverse=True)

    def create(self, project, title, body):
        title = clean_title(title)
        stamp = now()
        nid = uuid4().hex
        meta = dict(title=title, created=stamp, updated=stamp)
        with lock(project):
            atomic_write(self._folder(project) / f'{nid}.md', format_note(meta, (body or '').replace('\r\n', '\n')))
        return nid

    def update(self, project, nid, title, body, expected_version):
        """Save an edit. Header fields other than title and updated are kept."""
        target = self._file(project, nid)
        with lock(project):
            note = read_note(target)
            if expected_version != note['updated']:
                raise Conflict('This note changed while you were editing. Reopen it to see the latest version.')
            meta = {k: v for k, v in note.items() if k not in ('body', 'id')}
            meta.update(title=clean_title(title), updated=now())
            atomic_write(target, format_note(meta, (body or '').replace('\r\n', '\n')))
