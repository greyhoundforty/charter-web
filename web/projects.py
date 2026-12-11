"""The project directory, onboarding, links, and the project page with its tabs."""
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from flask import Blueprint, redirect, render_template, request, url_for
from werkzeug.utils import secure_filename

from errors import Conflict, NotFound
from storage import JsonDoc, now, read_json
from web.common import (
    chat_service,
    field,
    http_url,
    issue_snapshots,
    issue_tracker,
    project_dir,
    project_paths,
    root,
    summary,
)
from web.notes import read_note
from web.tags import selected_tags, tag_directory
from workspace import delete_project, project_stats

bp = Blueprint('projects', __name__)
LINK_TEMPLATE = Path(__file__).resolve().parents[1] / 'seed/links.json'


def links_from_form(doc):
    with doc.edit() as links:
        for key in links:
            value = request.form.get('href:' + key, request.form.get(key, links[key])).strip()
            links[key] = http_url(value, key) if value else ''


@bp.get('/')
def index():
    projects = [summary(p) for p in project_paths(root())]
    projects.sort(key=lambda p: p['created'], reverse=True)
    query = request.args.get('q', '').strip()
    shown = [p for p in projects if query.casefold() in p['name'].casefold()]
    return render_template('index.html', projects=shown, total=len(projects), query=query,
                           directory=tag_directory())


@bp.route('/new', methods=['GET', 'POST'])
def new():
    if request.method == 'GET':
        return render_template('form.html', links=read_json(LINK_TEMPLATE), directory=tag_directory())
    name = field('name', 120)
    slug = secure_filename(name).lower().replace('_', '-')
    slug = re.sub('[^a-z0-9-]', '', slug)[:48].strip('-') or 'project'
    pid = f'{slug}-{uuid4().hex[:8]}'
    with TemporaryDirectory(dir=root(), prefix='.onboard-') as scratch:
        path = Path(scratch) / pid
        path.mkdir()
        for folder in ['docs', 'notes', 'tasks', 'conversations']:
            (path / folder).mkdir()
        shutil.copyfile(LINK_TEMPLATE, path / 'links.json')
        links_from_form(JsonDoc(path / 'links.json'))
        issue_tracker().init(path)
        JsonDoc(path / 'project.json').write(dict(name=name, created=now(), tags=selected_tags()))
        issue_snapshots().save(path, [])
        path.rename(root() / pid)
    return redirect(url_for('projects.show', pid=pid))


@bp.get('/p/<slug:pid>')
def show(pid):
    path = project_dir(pid)
    tab = request.args.get('tab', 'notes')
    data = []
    snapshot = None
    if tab == 'notes':
        notes = (read_note(f) for f in (path/'notes').glob('*.md') if not f.is_symlink())
        data = sorted(notes, key=lambda n: n['updated'], reverse=True)
    elif tab == 'documents':
        data = sorted(f.name for f in (path/'docs').iterdir()
                      if not f.name.startswith('.') and f.is_file() and not f.is_symlink())
    elif tab == 'tasks':
        snapshot = issue_snapshots().read(path)
        data = snapshot['items']
    else:
        raise NotFound()
    return render_template('project.html', p=summary(path), tab=tab, items=data, snapshot=snapshot,
                           directory=tag_directory())


@bp.route('/p/<slug:pid>/links', methods=['GET', 'POST'])
def links(pid):
    path = project_dir(pid)
    if request.method == 'POST':
        links_from_form(JsonDoc(path / 'links.json'))
        return redirect(url_for('projects.show', pid=pid))
    p = summary(path)
    return render_template('form.html', p=p, links=p['links'])


@bp.post('/p/<slug:pid>/links/add')
def add_link(pid):
    path = project_dir(pid)
    label = field('label', 120)
    value = http_url(field('url', 4096), label)
    with JsonDoc(path / 'links.json').edit() as links:
        if label.casefold() in {key.casefold() for key in links}:
            raise Conflict('This link name already exists. Edit its URL in Project links.')
        links[label] = value
    return redirect(url_for('projects.links', pid=pid))


@bp.route('/p/<slug:pid>/tags', methods=['GET', 'POST'])
def edit_tags(pid):
    path = project_dir(pid)
    if request.method == 'POST':
        names = selected_tags()
        with JsonDoc(path / 'project.json').edit() as meta:
            meta['tags'] = names
        return redirect(url_for('projects.show', pid=pid))
    return render_template('project_tags.html', p=summary(path), directory=tag_directory())


@bp.route('/p/<slug:pid>/delete', methods=['GET', 'POST'])
def delete(pid):
    path = project_dir(pid)
    if request.method == 'POST':
        delete_project(path, chat_service().repo)
        return redirect(url_for('projects.index'))
    return render_template('project_delete.html', p=summary(path), stats=project_stats(path, issue_snapshots()))
