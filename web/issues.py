"""The task dashboard and project task actions. Views only read snapshots; writes go through the syncer."""
import re
from time import time

from flask import Blueprint, redirect, render_template, request, url_for

from beads import PRIORITIES
from engagements import month_key, parse_day, parse_month
from errors import ValidationError
from web.common import field, issue_snapshots, issue_syncer, issue_tracker, project_dir, project_paths, root, summary

bp = Blueprint('issues', __name__)


TASK_ID = re.compile(r'task-[a-z0-9.]+')


def form_date(key, required=False):
    """A ``YYYY-MM-DD`` form value as text, None when blank and optional. Anything else is a 400."""
    value = request.form.get(key, '').strip()
    if not value and not required:
        return None
    day = parse_day(value)
    if day is None:
        raise ValidationError('Choose a valid date.')
    return day.isoformat()


def create_issue(path):
    priority = request.form.get('priority', '2')
    if priority not in PRIORITIES:
        raise ValidationError('Choose a priority from P0 through P4.')
    title = field('title', 200)
    due = form_date('due')
    issue_syncer().change(path, lambda: issue_tracker().create(path, title, priority, due))


def back_to_calendar(pid, to=None):
    """The Engagements tab on the month and day the form was submitted from, or on ``to`` when a task moved there.

    Only validated dates are ever used in the redirect.
    """
    day = to or parse_day(request.form.get('day'))
    month = to.replace(day=1) if to else parse_month(request.form.get('month'))
    args = {}
    if month:
        args['month'] = month_key(month)
    if day:
        args['day'] = day.isoformat()
    return redirect(url_for('projects.show', pid=pid, tab='engagements', **args))


@bp.post('/p/<slug:pid>/tasks')
def task(pid):
    path = project_dir(pid)
    tid = request.form.get('close')
    if tid:
        if not TASK_ID.fullmatch(tid):
            raise ValidationError()
        issue_syncer().change(path, lambda: issue_tracker().close(path, tid))
    else:
        create_issue(path)
    if request.form.get('view') == 'engagements':
        return back_to_calendar(pid, None if tid else parse_day(request.form.get('due')))
    return redirect(url_for('projects.show', pid=pid, tab='tasks'))


@bp.post('/p/<slug:pid>/tasks/schedule')
def schedule(pid):
    """Put a task on a day, move it, or take it off the calendar (action=clear)."""
    path = project_dir(pid)
    tid = request.form.get('task', '')
    if not TASK_ID.fullmatch(tid):
        raise ValidationError()
    due = None if request.form.get('action') == 'clear' else form_date('due', required=True)
    issue_syncer().change(path, lambda: issue_tracker().set_due(path, tid, due))
    return back_to_calendar(pid, parse_day(due) if due else None)


@bp.post('/tasks/new')
def new():
    path = project_dir(field('project', 120))
    create_issue(path)
    return redirect(url_for('issues.dashboard', project=path.name, status='open'))


@bp.post('/tasks/sync')
def sync():
    selected = request.form.get('project', '')
    paths = [project_dir(selected)] if selected else project_paths(root())
    issue_syncer().sync_all(paths, time())
    if selected and request.form.get('view') == 'tasks':
        return redirect(url_for('projects.show', pid=selected, tab='tasks'))
    return redirect(url_for('issues.dashboard', project=selected, status=request.form.get('status', '')))


@bp.get('/issues')
def legacy_dashboard():
    """The dashboard used to live at /issues, so old bookmarks keep working."""
    query = request.query_string.decode('latin-1')
    return redirect(url_for('issues.dashboard') + ('?' + query if query else ''), 301)


@bp.get('/tasks')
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
                           pending=pending, oldest_sync=min(stamps, default=None),
                           status=status,
                           statuses=['open', 'in_progress', *sorted(statuses - {'open', 'in_progress'})])
