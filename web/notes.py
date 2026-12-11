"""Markdown notes, including notes saved from Bob chats."""
from flask import Blueprint, redirect, render_template, request, url_for

from errors import NotFound, ValidationError
from ids import is_hex32
from notes import clean_title, draft_from_chat, title_from_question
from web.common import chat_service, note_repo, project_dir, summary

bp = Blueprint('notes', __name__)


def chat_draft(path, conversation, turn):
    """A prefilled note from a Bob chat. Anything that does not exist or has no reply is a 404."""
    if not is_hex32(conversation or ''):
        raise NotFound()
    chat = chat_service().repo.read(path, conversation)
    return draft_from_chat(chat, conversation, turn)


def posted_source(path):
    """The source of a note being created from a chat draft, re-checked against the saved conversation."""
    conversation = request.form.get('source_conversation')
    if not conversation:
        return None
    try:
        return chat_draft(path, conversation, request.form.get('source_turn') or None)['source']
    except NotFound:
        raise ValidationError('The Bob reply this note was saved from no longer exists.') from None


def source_link(path, note):
    """Where a note came from, for its back-link; None when there is no source or the chat is gone."""
    source = note.get('source')
    if not source:
        return None
    try:
        chat = chat_service().repo.read(path, source['conversation'])
    except (NotFound, OSError, ValueError, KeyError, TypeError):
        return None                                     # a missing or unreadable chat just means no back-link
    return dict(conversation=source['conversation'], turn=source.get('turn'),
                title=title_from_question(chat['turns'][0]['question']) if chat['turns'] else 'Bob chat')


@bp.route('/p/<slug:pid>/note', defaults={'nid': None}, methods=['GET', 'POST'])
@bp.route('/p/<slug:pid>/note/<hex32:nid>', methods=['GET', 'POST'])
def edit(pid, nid):
    path = project_dir(pid)
    repo = note_repo()
    if request.method == 'POST':
        title, body = request.form.get('title', ''), request.form.get('body', '')
        if nid:
            repo.update(path, nid, title, body, request.form.get('version'))
        else:
            title = clean_title(title)                  # the title is checked first, as before
            repo.create(path, title, body, source=posted_source(path))
        return redirect(url_for('projects.show', pid=pid))
    item = repo.read(path, nid) if nid else {}
    draft = None
    if not nid and request.args.get('chat'):
        draft = chat_draft(path, request.args['chat'], request.args.get('turn') or None)
    return render_template('note.html', p=summary(path), item=item, draft=draft, source=source_link(path, item))
