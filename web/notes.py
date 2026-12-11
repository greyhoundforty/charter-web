"""Markdown notes."""
from flask import Blueprint, redirect, render_template, request, url_for

from web.common import note_repo, project_dir, summary

bp = Blueprint('notes', __name__)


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
            repo.create(path, title, body)
        return redirect(url_for('projects.show', pid=pid))
    return render_template('note.html', p=summary(path), item=repo.read(path, nid) if nid else {})
