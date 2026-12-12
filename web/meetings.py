"""The meetings Inbox, and the actions that place a meeting on a project or turn it into a task or note."""
from flask import Blueprint, current_app, redirect, render_template, request, url_for

from engagements import parse_day
from errors import NotFound, ValidationError
from meetings import note_for
from web.common import (
    field,
    issue_syncer,
    issue_tracker,
    meeting_store,
    note_repo,
    project_dir,
    project_paths,
    root,
    summary,
)
from web.issues import back_to_calendar

bp = Blueprint('meetings', __name__)


@bp.before_request
def feature_on():
    if meeting_store() is None:
        raise NotFound()


def project_names():
    return {p.name: summary(p)['name'] for p in project_paths(root())}


@bp.get('/meetings')
def inbox():
    names = project_names()
    return render_template('meetings.html', waiting=meeting_store().inbox(names), names=names,
                           folder_ok=current_app.config['CHARTER'].meetings_dir.is_dir())


@bp.post('/meetings/<hex32:key>/assign')
def assign(key):
    pid = field('project', 120)
    project_dir(pid)
    keyword = request.form.get('keyword', '').strip()
    if len(keyword) > 60:
        raise ValidationError('Keep the keyword under 60 characters.')
    meeting_store().assign(key, pid, keyword)
    return redirect(url_for('meetings.inbox'))


@bp.post('/meetings/<hex32:key>/dismiss')
def dismiss(key):
    meeting_store().dismiss(key)
    return redirect(url_for('meetings.inbox'))


def own_meeting(pid, key):
    """The project folder and the meeting, when the meeting has been placed on that project."""
    path = project_dir(pid)
    found = meeting_store().all().get(key)
    if not found or found['project'] != pid:
        raise NotFound()
    return path, found


@bp.post('/p/<slug:pid>/meetings/<hex32:key>/task')
def make_task(pid, key):
    path, found = own_meeting(pid, key)
    if not found['task']:
        made = {}

        def create():
            made['issue'] = issue_tracker().create(path, found['title'] or 'Meeting', '2', found['day'])
            return made['issue']

        issue_syncer().change(path, create)
        issue = made['issue']
        meeting_store().link(key, task=(issue.get('id') if isinstance(issue, dict) else '') or True)
    return back_to_calendar(pid, parse_day(found['day']))


@bp.post('/p/<slug:pid>/meetings/<hex32:key>/note')
def make_note(pid, key):
    path, found = own_meeting(pid, key)
    if not found['note']:
        title, body = note_for(found)
        meeting_store().link(key, note=note_repo().create(path, title, body))
    return back_to_calendar(pid, parse_day(found['day']))
