"""The meetings Inbox, and the actions that place a meeting on a project or turn it into a task or note."""
from flask import Blueprint, current_app, redirect, render_template, request, url_for

from errors import NotFound, ValidationError
from web.common import field, meeting_store, project_dir, project_paths, root, summary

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
