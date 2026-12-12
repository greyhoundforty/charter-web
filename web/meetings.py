"""The meetings Inbox, and the actions that place a meeting on a project or turn it into a task or note."""
from flask import Blueprint, current_app, redirect, render_template, request, url_for

from engagements import parse_day
from errors import NotFound, ValidationError
from meetings import guess_project_name, note_for
from storage import lock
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
from web.projects import create_project
from workspace import delete_project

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
    store = meeting_store()
    return render_template('meetings.html', waiting=store.inbox(names), dismissed=store.dismissed(), names=names,
                           guess=guess_project_name,
                           folder_ok=current_app.config['CHARTER'].meetings_dir.is_dir())


@bp.post('/meetings/<hex32:key>/assign')
def assign(key):
    # A Confirm button comes before the dropdown in the form, so when both send a project the later one is the
    # person's pick: it is what they chose in the dropdown, even if Enter pressed the Confirm button.
    picked = [v.strip() for v in request.form.getlist('project') if v.strip()]
    if not picked or len(picked[-1]) > 120:
        raise ValidationError('Choose a project.')
    pid = picked[-1]
    project_dir(pid)
    keyword = request.form.get('keyword', '').strip()
    if len(keyword) > 60:
        raise ValidationError('Keep the keyword under 60 characters.')
    meeting_store().assign(key, pid, keyword)
    return redirect(url_for('meetings.inbox'))


@bp.post('/meetings/<hex32:key>/create-project')
def create_project_for(key):
    """Make a new project for a meeting and put the meeting on it, so new clients start from the Inbox.

    A meeting that already sits on a project is left alone: a repeat press or an old browser tab must not make a
    second project or move it.
    """
    name = field('name', 120)
    store = meeting_store()
    with acting(None, key):
        found = store.all().get(key)
        if found is None:
            raise NotFound()
        if found['project'] and (root() / found['project'] / 'project.json').is_file():
            return redirect(url_for('meetings.inbox'))
        pid = create_project(name)
        try:
            store.assign(key, pid)
        except Exception:
            delete_project(root() / pid)         # no empty project left behind when the meeting cannot be placed
            raise
    return redirect(url_for('meetings.inbox'))


@bp.post('/meetings/dismiss-all')
def dismiss_all():
    meeting_store().dismiss_all(project_names())
    return redirect(url_for('meetings.inbox'))


@bp.post('/meetings/<hex32:key>/restore')
def restore(key):
    meeting_store().restore(key)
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


def acting(pid, key):
    """Serialise the actions on meetings, so a double press cannot make two tasks or two notes.

    Waiting for the lock and then reading the meeting again is what makes the second press see the first.
    """
    store = meeting_store()
    store.folder.mkdir(exist_ok=True)
    return lock(store.folder, '.actions.lock')


@bp.post('/p/<slug:pid>/meetings/<hex32:key>/task')
def make_task(pid, key):
    with acting(pid, key):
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
    with acting(pid, key):
        path, found = own_meeting(pid, key)
        if not found['note']:
            title, body = note_for(found)
            meeting_store().link(key, note=note_repo().create(path, title, body))
    return back_to_calendar(pid, parse_day(found['day']))


@bp.post('/p/<slug:pid>/meetings/<hex32:key>/unassign')
def unassign(pid, key):
    with acting(pid, key):
        _, found = own_meeting(pid, key)
        meeting_store().unassign(key)
    return back_to_calendar(pid, parse_day(found['day']))
