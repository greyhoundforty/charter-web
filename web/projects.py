"""The project directory, onboarding, links, and the project page with its tabs."""
import re
import shutil
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from flask import Blueprint, redirect, render_template, request, url_for
from werkzeug.utils import secure_filename

from engagements import calendar_context
from errors import Conflict, NotFound, ValidationError
from meetings import by_day
from storage import JsonDoc, now, read_json
from web.common import (
    field,
    http_url,
    issue_snapshots,
    issue_tracker,
    meeting_store,
    note_repo,
    project_dir,
    project_paths,
    root,
    summary,
)
from web.tags import docs_search, selected_tags, tag_directory, tag_doc, tag_name
from workspace import delete_project, project_stats

NAME_LIMIT = 120

bp = Blueprint('projects', __name__)
ACCENT_COUNT = 8                   # the colours themselves are the .accent-0 to .accent-7 rules in static/style.css
LINK_TEMPLATE = Path(__file__).resolve().parents[1] / 'seed/links.json'


def links_from_form(doc):
    with doc.edit() as links:
        for key in links:
            value = request.form.get('href:' + key, request.form.get(key, links[key])).strip()
            links[key] = http_url(value, key) if value else ''


def accents(projects):
    """An accent colour number per project id.

    Each project prefers a colour derived from its id, so the same project gets the same colour on any machine. Projects
    are placed oldest first and a taken colour moves on to the next free one, so any eight projects in a row differ.
    Adding newer projects never changes an existing project's colour, and deleting one frees its colour for a later
    project without moving the rest, except any that had been bumped by it.
    """
    colours, taken = {}, set()
    for project in sorted(projects, key=lambda p: (p['created'], p['id'])):
        if len(taken) == ACCENT_COUNT:
            taken.clear()                                  # every colour is in use: start another round
        number = zlib.crc32(project['id'].encode()) % ACCENT_COUNT
        while number in taken:
            number = (number + 1) % ACCENT_COUNT
        taken.add(number)
        colours[project['id']] = number
    return colours


@bp.get('/')
def index():
    projects = [summary(p) for p in project_paths(root())]
    projects.sort(key=lambda p: p['created'], reverse=True)
    colours = accents(projects)                       # from every project, so searching never changes a colour
    query = request.args.get('q', '').strip()
    shown = [p for p in projects if query.casefold() in p['name'].casefold()]
    return render_template('index.html', projects=shown, total=len(projects), query=query,
                           directory=tag_directory(), accents=colours)


def create_project(name, tags=lambda: [], links_from_request=False, links=None, fill=None):
    """Create a project folder with its Beads tracker, and return its id.

    The folder is built under a hidden scratch name and renamed into place at the end, so a failure part way
    leaves no half-made project in the listing. ``tags`` is called once the links and the tracker have succeeded,
    because choosing tags can add them to the shared directory and a failed creation must not leave those behind.
    ``fill(path)``, if given, adds notes, tasks and the like while the folder is still hidden, so a project is never
    listed half full, even if the process dies part way.
    """
    slug = secure_filename(name).lower().replace('_', '-')
    slug = re.sub('[^a-z0-9-]', '', slug)[:48].strip('-') or 'project'
    pid = f'{slug}-{uuid4().hex[:8]}'
    with TemporaryDirectory(dir=root(), prefix='.onboard-') as scratch:
        path = Path(scratch) / pid
        path.mkdir()
        for folder in ['docs', 'notes', 'tasks']:
            (path / folder).mkdir()
        shutil.copyfile(LINK_TEMPLATE, path / 'links.json')
        if links_from_request:
            links_from_form(JsonDoc(path / 'links.json'))
        if links:
            with JsonDoc(path / 'links.json').edit() as doc:
                doc.update(links)
        issue_tracker().init(path)
        JsonDoc(path / 'project.json').write(dict(name=name, created=now(), tags=tags()))
        issue_snapshots().save(path, [])
        if fill:
            fill(path)
        path.rename(root() / pid)
    return pid


@bp.route('/new', methods=['GET', 'POST'])
def new():
    if request.method == 'GET':
        return render_template('form.html', links=read_json(LINK_TEMPLATE), directory=tag_directory())
    name = field('name', 120)
    return redirect(url_for('projects.show', pid=create_project(name, selected_tags, links_from_request=True)))


@bp.get('/p/<slug:pid>')
def show(pid):
    path = project_dir(pid)
    tab = request.args.get('tab', 'notes')
    data = []
    snapshot = None
    cal = None
    if tab == 'notes':
        data = note_repo().list(path)
    elif tab == 'documents':
        data = sorted(f.name for f in (path/'docs').iterdir()
                      if not f.name.startswith('.') and f.is_file() and not f.is_symlink())
    elif tab == 'tasks':
        snapshot = issue_snapshots().read(path)
        data = snapshot['items']
    elif tab == 'engagements':
        snapshot = issue_snapshots().read(path)
        cal = calendar_context(snapshot['items'], request.args.get('month'), request.args.get('day'))
        store = meeting_store()
        cal['meeting_days'] = by_day(store.for_project(pid)) if store else {}
    else:
        raise NotFound()
    return render_template('project.html', p=summary(path), tab=tab, items=data, snapshot=snapshot,
                           directory=tag_directory(), cal=cal)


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


@bp.post('/p/<slug:pid>/tags/add')
def add_tag(pid):
    """Add tags to a project without touching the ones it has: one picked from the directory and/or a new one."""
    path = project_dir(pid)
    names = []
    chosen = request.form.get('tag', '').strip()
    if chosen:
        if chosen not in tag_directory():
            raise ValidationError('Choose a tag from the list, or type a new one.')
        names.append(chosen)
    if request.form.get('new_tag', '').strip():
        names.append(tag_name(request.form['new_tag']))
    if not names:
        raise ValidationError('Choose or type a tag to add.')
    with tag_doc().edit() as directory:
        for name in names:
            directory.setdefault(name, docs_search(name))
    with JsonDoc(path / 'project.json').edit() as meta:
        meta['tags'] = sorted(set(meta.get('tags', [])) | set(names))
    return redirect(url_for('projects.show', pid=pid))


@bp.route('/p/<slug:pid>/delete', methods=['GET', 'POST'])
def delete(pid):
    path = project_dir(pid)
    if request.method == 'POST':
        delete_project(path)
        return redirect(url_for('projects.index'))
    return render_template('project_delete.html', p=summary(path), stats=project_stats(path, issue_snapshots()))
