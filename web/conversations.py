"""Saved conversations with Bob, per project."""
from uuid import uuid4

from flask import Blueprint, redirect, render_template, request, url_for

from web.common import chat_service, field, note_repo, project_dir, summary

bp = Blueprint('conversations', __name__)


def send_question(path, cid):
    chat_service().ask(path, cid, request.form.get('question'), request.form.get('version'))
    return redirect(url_for('conversations.show', pid=path.name, cid=cid))


@bp.get('/p/<slug:pid>/conversations')
def index(pid):
    path = project_dir(pid)
    query = request.args.get('q', '').strip()
    return render_template('conversations.html', p=summary(path), query=query, new_id=uuid4().hex,
                           chats=chat_service().repo.search(path, query))


@bp.get('/p/<slug:pid>/conversations/<hex32:cid>')
def show(pid, cid):
    path = project_dir(pid)
    return render_template('conversation.html', p=summary(path), chat=chat_service().repo.read(path, cid), cid=cid,
                           saved=note_repo().sources(path, cid))


@bp.post('/p/<slug:pid>/conversations/<hex32:cid>')
def ask(pid, cid):
    return send_question(project_dir(pid), cid)


@bp.post('/issues/ask-bob')
def dashboard_ask():
    return send_question(project_dir(field('project', 120)), field('cid', 32))
