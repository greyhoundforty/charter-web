"""Project notes and Bob drafts, with no Flask dependency.

A note is ``notes/<id>.md``: a JSON header inside an HTML comment, a blank line, then the Markdown body.
The header holds ``title``, ``created`` and ``updated``, and for notes saved from a Bob chat a ``source``:
``{"conversation": <id>}`` for a whole conversation or ``{"conversation": <id>, "turn": <index>}`` for one reply.
"""
import json
import logging
from uuid import uuid4

from errors import Conflict, NotFound, ValidationError
from ids import is_hex32
from storage import atomic_write, display_time, lock, now

log = logging.getLogger('charter.notes')
TITLE_LIMIT = 200
DRAFT_TITLE_LIMIT = 100
_GT = chr(92) + 'u003e'          # the JSON escape for ">", so a title cannot end the HTML comment early


def format_note(meta, body):
    header = json.dumps(meta).replace('-->', '--' + _GT)
    return f'<!-- {header} -->\n\n{body}'


def parse_note(text):
    header, body = text.split('\n\n', 1)
    return json.loads(header.removeprefix('<!-- ').removesuffix(' -->')), body


def clean_source(value):
    """A valid ``source`` or None. Hand-edited or foreign values are dropped rather than trusted."""
    if not isinstance(value, dict) or not isinstance(value.get('conversation'), str):
        return None
    if not is_hex32(value['conversation']):
        return None
    turn = value.get('turn')
    if turn is None:
        return dict(conversation=value['conversation'])
    if isinstance(turn, int) and not isinstance(turn, bool) and turn >= 0:
        return dict(conversation=value['conversation'], turn=turn)
    return None


def clean_title(value):
    title = (value or '').strip()
    if not title or len(title) > TITLE_LIMIT:
        raise ValidationError(f'Enter a title between 1 and {TITLE_LIMIT} characters.')
    return title


def read_note(path):
    meta, body = parse_note(path.read_text())
    note = {**meta, 'body': body, 'id': path.stem}
    source = clean_source(meta.get('source'))
    if source:
        note['source'] = source
    else:
        note.pop('source', None)
    return note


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

    def create(self, project, title, body, source=None):
        title = clean_title(title)
        stamp = now()
        meta = dict(title=title, created=stamp, updated=stamp)
        if source:
            meta['source'] = source
        nid = uuid4().hex
        with lock(project):
            atomic_write(self._folder(project) / f'{nid}.md', format_note(meta, (body or '').replace('\r\n', '\n')))
        return nid

    def update(self, project, nid, title, body, expected_version):
        """Save an edit. Header fields other than title and updated, such as ``source``, are kept."""
        target = self._file(project, nid)
        with lock(project):
            note = read_note(target)
            if expected_version != note['updated']:
                raise Conflict('This note changed while you were editing. Reopen it to see the latest version.')
            meta = {k: v for k, v in note.items() if k not in ('body', 'id')}
            meta.update(title=clean_title(title), updated=now())
            atomic_write(target, format_note(meta, (body or '').replace('\r\n', '\n')))

    def sources(self, project, conversation):
        """Notes saved from one conversation: ``{turn: [notes]}``, with the key None for the whole conversation."""
        found = []
        for file in self._folder(project).glob('*.md'):
            if file.is_symlink():
                continue
            try:
                with file.open(encoding='utf-8', errors='replace') as handle:
                    meta = json.loads(handle.readline().strip().removeprefix('<!-- ').removesuffix(' -->'))
                source = clean_source(meta.get('source'))
                if source and source['conversation'] == conversation:
                    found.append((meta.get('updated', ''), source.get('turn'), dict(id=file.stem, title=meta['title'])))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                log.warning('Skipping unreadable note %s', file.name)       # never let one bad note break a chat page
        grouped = {}
        for _, turn, note in sorted(found, key=lambda item: item[0], reverse=True):
            grouped.setdefault(turn, []).append(note)
        return grouped


def title_from_question(question, limit=DRAFT_TITLE_LIMIT):
    """The first non-empty line of the question, tidied and shortened."""
    for line in (question or '').splitlines():
        line = ' '.join(line.split())
        if line:
            return line if len(line) <= limit else line[:limit - 1].rstrip() + '…'
    return 'Bob chat'


def transcript(chat):
    """The conversation as Markdown. Turns without a reply are left out."""
    parts = []
    for turn in chat['turns']:
        if not turn.get('reply'):
            continue
        question = turn['question'].strip()
        quoted = '\n'.join(f'> {line}' if line else '>' for line in question.splitlines())
        parts.append(f"**You** · {display_time(turn['asked'])}\n\n{quoted}\n\n"
                     f"**Bob** · {display_time(turn.get('finished') or turn['asked'])}\n\n{turn['reply'].strip()}")
    return '\n\n---\n\n'.join(parts)


def draft_from_chat(chat, conversation, turn=None):
    """Title, body and source for a new note made from one reply, or from the whole conversation.

    ``turn`` is an index as text or an int; None means the whole conversation. Raises NotFound when there is
    nothing to save, so a forged conversation or turn can never produce a note.
    """
    turns = chat['turns']
    if not turns:
        raise NotFound()
    title = title_from_question(turns[0]['question'])
    if turn is None:
        body = transcript(chat)
        if not body:
            raise NotFound()
        return dict(title=title, body=body, source=dict(conversation=conversation), kind='conversation')
    text = str(turn)
    if not text.isascii() or not text.isdigit() or len(text) > len(str(len(turns))):
        raise NotFound()                      # also keeps int() away from absurdly long digit strings
    index = int(text)
    if str(index) != text or index >= len(turns) or not turns[index].get('reply'):
        raise NotFound()
    return dict(title=title_from_question(turns[index]['question']), body=turns[index]['reply'].strip(),
                source=dict(conversation=conversation, turn=index), kind='reply')
