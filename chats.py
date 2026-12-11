"""Project conversations: storage and the ask-a-question workflow, with no Flask dependency.

Each conversation is ``<project>/conversations/<id>.json`` holding ``turns`` and ``updated``.
"""
import fcntl
import logging
from contextlib import ExitStack, contextmanager

from errors import AssistantError, Conflict, NotFound, ValidationError
from ids import is_hex32
from storage import JsonDoc, now

QUESTION_LIMIT = 12000
log = logging.getLogger('charter.chats')


class ChatRepo:
    def folder(self, project):
        folder = project / 'conversations'
        if folder.is_symlink():
            raise ValidationError('The conversations folder must be inside the project.')
        folder.mkdir(exist_ok=True)
        return folder

    def ids(self, project):
        """Ids of the project's saved conversations. Does not create the folder."""
        folder = project / 'conversations'
        if folder.is_symlink() or not folder.is_dir():
            return set()
        return {f.stem for f in folder.glob('*.json') if f.is_file() and not f.is_symlink() and is_hex32(f.stem)}

    def doc(self, project, cid):
        """The conversation's JSON document. The file need not exist yet."""
        if not is_hex32(cid):
            raise NotFound()
        target = self.folder(project) / (cid + '.json')
        if target.is_symlink():
            raise NotFound()
        return JsonDoc(target, default=dict(turns=[]))

    def read(self, project, cid):
        doc = self.doc(project, cid)
        if not doc.exists():
            raise NotFound()
        return doc.read()

    def search(self, project, query):
        """Conversations with a question containing ``query``, newest first."""
        found = []
        for file in self.folder(project).glob('*.json'):
            if file.is_symlink() or not is_hex32(file.stem):
                continue
            chat = JsonDoc(file).read()
            questions = [t['question'] for t in chat['turns']]
            match = next((q for q in questions if query.casefold() in q.casefold()), None)
            if match is not None:
                found.append(dict(id=file.stem, title=questions[0], match=match, updated=chat['updated']))
        found.sort(key=lambda chat: chat['updated'], reverse=True)
        return found

    @contextmanager
    def quiesced(self, project):
        """Hold every existing conversation lock of the project, or raise Conflict if Bob is answering one.

        Used while a project is removed: no reply can start, or be in flight, until the block exits.
        """
        folder = project / 'conversations'
        locks = [] if folder.is_symlink() or not folder.is_dir() else sorted(folder.glob('.*.lock'))
        with ExitStack() as stack:
            for lock_file in locks:
                if lock_file.is_symlink():
                    continue
                handle = stack.enter_context(lock_file.open('a'))
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise Conflict('Bob is answering a conversation in this project. '
                                   'Wait for the reply, then try again.') from None
            yield

    @contextmanager
    def exclusive(self, project, cid):
        """Hold the conversation for one writer; a second concurrent writer gets Conflict."""
        with (self.folder(project) / ('.' + cid + '.lock')).open('a') as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Conflict('Bob is answering this conversation. '
                               'Reopen it before sending another question.') from None
            yield


class ChatService:
    def __init__(self, repo, assistant):
        self.repo = repo
        self.assistant = assistant

    def ask(self, project, cid, question, expected_version):
        """Record a question, get the assistant's reply, and record that or the failure.

        ``expected_version`` is the number of turns the caller last saw (as text, from a form).
        The question is saved before the assistant runs, so it survives a crash or timeout.
        """
        doc = self.repo.doc(project, cid)
        question = (question or '').strip()
        if not question or len(question) > QUESTION_LIMIT:
            raise ValidationError(f'Enter a question between 1 and {QUESTION_LIMIT} characters.')
        with self.repo.exclusive(project, cid):
            chat = doc.read()
            if expected_version != str(len(chat['turns'])):
                raise Conflict('This conversation has changed. Reopen it to see the saved messages.')
            stamp = now()
            turn = dict(question=question, asked=stamp)
            chat['turns'].append(turn)
            chat['updated'] = stamp
            doc.write(chat)
            try:
                turn['reply'] = self.assistant.reply(project, chat['turns'])
            except AssistantError as exc:
                turn['error'] = str(exc)
            except Exception:
                log.exception('Assistant failed unexpectedly for conversation %s', cid)
                turn['error'] = 'The assistant failed unexpectedly. Check the Charter server log.'
            turn['finished'] = chat['updated'] = now()
            doc.write(chat)
        return chat
