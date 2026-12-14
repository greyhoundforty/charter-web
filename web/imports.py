"""Importing projects from the macOS Charter app: the function that imports one project, and the pages."""
import logging
from time import monotonic, time

from flask import Blueprint, redirect, render_template, request, url_for

from errors import DomainError, NotFound, ValidationError
from importer import DETAILS_TITLE, ImportedProject, Result, Stage, load, map_project
from storage import read_json
from web.common import issue_syncer, issue_tracker, note_repo, project_paths, root
from web.projects import NAME_LIMIT, create_project
from web.tags import remember_tags

log = logging.getLogger('charter.import')
BATCH = 10            # at most this many projects per confirmation ...
BUDGET_SECONDS = 60   # ... and no new project is started after this long ...
ROW_BUDGET = 5000     # ... or once this many notes and tasks have been imported (about 6 s a project with real Beads)

bp = Blueprint('imports', __name__)


def existing_names():
    """The names of this workspace's projects, lower-cased, for spotting duplicates."""
    names = set()
    for path in project_paths(root()):
        try:
            names.add(str(read_json(path / 'project.json')['name']).casefold())
        except (OSError, ValueError, KeyError):
            continue
    return names


def unique_name(name, existing):
    """``name``, or ``name (imported)``, ``name (imported 2)`` and so on, so it is not in ``existing``."""
    if name.casefold() not in existing:
        return name
    number = 1
    while True:
        suffix = ' (imported)' if number == 1 else f' (imported {number})'
        candidate = name[:NAME_LIMIT - len(suffix)].rstrip() + suffix
        if candidate.casefold() not in existing:
            return candidate
        number += 1


def import_project(item: ImportedProject, existing: set) -> Result:
    """Create one project from ``item``. Never raises an ordinary error: a failure sets ``error``.

    The notes and tasks are added while the folder is still hidden, so a failure, or a process that dies, leaves
    no project behind.
    """
    name = unique_name(item.name, existing)

    def tags():
        remember_tags(item.tags)
        return list(item.tags)

    def fill(path):
        notes = note_repo()
        for note in item.notes:
            notes.create(path, note['title'], note['body'], created=note['created'])
        if item.details:
            notes.create(path, DETAILS_TITLE, item.details)
        if item.tasks:
            issue_tracker().import_issues(path, item.tasks)
            issue_syncer().sync(path, time())

    try:
        pid = create_project(name, tags=tags, links=item.links, fill=fill)
        existing.add(name.casefold())
        return Result(item.index, name, pid, notes=len(item.notes) + bool(item.details), tasks=len(item.tasks),
                      warnings=list(item.warnings))
    except Exception as exc:
        if not isinstance(exc, DomainError):
            log.exception('Importing %r failed', item.name)
        message = exc.message if isinstance(exc, DomainError) and exc.message else 'The project could not be created.'
        return Result(item.index, name, None, warnings=list(item.warnings), error=message)


def staged(token):
    """The staged export's mapped projects and the indexes already imported. A missing or unreadable one is a 404."""
    data, done = Stage(root()).load(token)
    try:
        bundle = load(data)
    except ValidationError:
        raise NotFound() from None
    return [map_project(raw, i, bundle.exported) for i, raw in enumerate(bundle.projects)], done


def choose(form, items, done):
    """The indexes ticked in the form that can still be imported, in order and without repeats."""
    chosen = []
    for value in form.getlist('project'):
        if value.isdigit() and int(value) < len(items) and int(value) not in chosen:
            index = int(value)
            if index not in done and not items[index].problems:
                chosen.append(index)
    return chosen


@bp.route('/import', methods=['GET', 'POST'])
def start():
    stage = Stage(root())
    error = None
    if request.method == 'POST':
        upload = request.files.get('file')
        try:
            if upload is None or not upload.filename:
                raise ValidationError('Choose the export file first.')
            data = upload.read()
            load(data)                                        # refuse a file that is not an export before keeping it
            return redirect(url_for('imports.preview', token=stage.save(data)))
        except ValidationError as exc:
            error = exc.message
    else:
        stage.sweep()
    return render_template('import.html', error=error), 400 if error else 200


@bp.get('/import/<hex32:token>')
def preview(token):
    items, done = staged(token)
    existing = existing_names()
    rows = [dict(item=item, imported=item.index in done, duplicate=item.name.casefold() in existing and bool(item.name))
            for item in items]
    return render_template('import_preview.html', token=token, rows=rows, batch=BATCH)


@bp.post('/import/<hex32:token>')
def run(token):
    stage = Stage(root())
    with stage.exclusive(token):                     # a double click or a second tab waits, then finds nothing left
        items, done = staged(token)
        chosen = choose(request.form, items, done)
        if not chosen:
            return redirect(url_for('imports.preview', token=token))
        existing = existing_names()
        results, rows, started = [], 0, monotonic()
        for index in chosen[:BATCH]:
            if results and (monotonic() - started > BUDGET_SECONDS or rows >= ROW_BUDGET):
                break
            result = import_project(items[index], existing)
            results.append(result)
            rows += len(items[index].tasks) + len(items[index].notes)
            if result.pid:
                done = list(done) + [index]
                try:
                    stage.mark_done(token, [index])            # as each one finishes, so nothing is done twice
                except NotFound:
                    pass
        waiting = chosen[len(results):]
        remaining = [i.index for i in items if not i.problems and i.index not in done]
        if not remaining:
            stage.delete(token)
    return render_template('import_result.html', token=token, results=results, waiting=waiting, remaining=remaining,
                           batch=BATCH, failed=sum(1 for r in results if r.error))
