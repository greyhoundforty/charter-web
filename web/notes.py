"""Markdown notes: ``notes/<id>.md`` with a JSON header in an HTML comment."""
import json
from uuid import uuid4

from flask import Blueprint, redirect, render_template, request, url_for

from errors import Conflict, NotFound
from storage import atomic_write, lock, now
from web.common import field, project_dir, summary

bp = Blueprint('notes', __name__)


def read_note(path):
    header, body = path.read_text().split('\n\n', 1)
    return dict(**json.loads(header.removeprefix('<!-- ').removesuffix(' -->')), body=body, id=path.stem)


@bp.route('/p/<slug:pid>/note', defaults={'nid': None}, methods=['GET', 'POST'])
@bp.route('/p/<slug:pid>/note/<hex32:nid>', methods=['GET', 'POST'])
def edit(pid, nid):
    path = project_dir(pid)
    target = path/'notes'/f'{nid or uuid4().hex}.md'
    if nid and (not target.is_file() or target.is_symlink()):
        raise NotFound()
    with lock(path):
        item = read_note(target) if nid else {}
        if request.method == 'POST':
            if nid and request.form.get('version') != item['updated']:
                raise Conflict('This note changed while you were editing. Reopen it to see the latest version.')
            stamp = now()
            meta = dict(title=field('title', 200), created=item.get('created', stamp), updated=stamp)
            body = request.form.get('body', '').replace('\r\n', '\n')
            atomic_write(target, '<!-- '+json.dumps(meta).replace('-->', r'--\u003e')+' -->\n\n'+body)
            return redirect(url_for('projects.show', pid=pid))
    return render_template('note.html', p=summary(path), item=item)
