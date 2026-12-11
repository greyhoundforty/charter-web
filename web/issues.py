"""The issues dashboard and project task actions. Views only read snapshots; writes go through the syncer."""
import re
from time import time
from uuid import uuid4

from flask import Blueprint, redirect, render_template, request, url_for

from beads import PRIORITIES
from errors import ValidationError
from web.common import field, issue_snapshots, issue_syncer, issue_tracker, project_dir, project_paths, root, summary

bp = Blueprint('issues', __name__)


def create_issue(path):
    priority = request.form.get('priority', '2')
    if priority not in PRIORITIES:
        raise ValidationError('Choose a priority from P0 through P4.')
    title = field('title', 200)
    issue_syncer().change(path, lambda: issue_tracker().create(path, title, priority))


@bp.post('/p/<slug:pid>/tasks')
def task(pid):
    path = project_dir(pid)
    tid = request.form.get('close')
    if tid:
        if not re.fullmatch(r'task-[a-z0-9.]+', tid):
            raise ValidationError()
        issue_syncer().change(path, lambda: issue_tracker().close(path, tid))
    else:
        create_issue(path)
    return redirect(url_for('projects.show', pid=pid, tab='tasks'))


@bp.post('/issues/new')
def new():
    path = project_dir(field('project', 120))
    create_issue(path)
    return redirect(url_for('issues.dashboard', project=path.name, status='open'))


@bp.post('/issues/sync')
def sync():
    selected = request.form.get('project', '')
    paths = [project_dir(selected)] if selected else project_paths(root())
    issue_syncer().sync_all(paths, time())
    if selected and request.form.get('view') == 'tasks':
        return redirect(url_for('projects.show', pid=selected, tab='tasks'))
    return redirect(url_for('issues.dashboard', project=selected, status=request.form.get('status', '')))


@bp.get('/issues')
def dashboard():
    rows, failed, pending, stamps = [], [], [], []
    projects = sorted((summary(p) for p in project_paths(root())), key=lambda p: p['name'].casefold())
    selected = request.args.get('project', '')
    status = request.args.get('status', '')
    statuses = {'open', 'in_progress', 'blocked', 'deferred', 'closed'}
    for p in projects:
        if selected and selected != p['id']:
            continue
        snapshot = issue_snapshots().read(root() / p['id'])
        if snapshot['failed']:
            failed.append(p['name'])
        elif not snapshot['synced']:
            pending.append(p['name'])
        if snapshot['synced']:
            stamps.append(snapshot['synced'])
        for issue in snapshot['items']:
            if issue['status'] == 'tombstone':
                continue
            statuses.add(issue['status'])
            if not status or issue['status'] == status:
                rows.append(dict(issue=issue, project=p))
    rows.sort(key=lambda r: (r['issue']['priority'], r['project']['name'].casefold(), r['issue']['created_at']))
    # ?partial=1 returns only the count and results, which the dashboard's auto-refresh swaps in.
    template = '_issue_fragment.html' if request.args.get('partial') == '1' else 'issues.html'
    return render_template(template, projects=projects, rows=rows, selected=selected, failed=failed,
                           new_chat_id=uuid4().hex, pending=pending, oldest_sync=min(stamps, default=None),
                           status=status,
                           statuses=['open', 'in_progress', *sorted(statuses - {'open', 'in_progress'})])
