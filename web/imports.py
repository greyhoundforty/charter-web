"""Importing projects from the macOS Charter app: the function that imports one project, and the pages."""
import logging
from time import time

from errors import DomainError
from importer import DETAILS_TITLE, MAX_ITEMS, ImportedProject, Result  # noqa: F401
from storage import read_json
from web.common import issue_syncer, issue_tracker, note_repo, project_paths, root
from web.projects import NAME_LIMIT, create_project
from web.tags import remember_tags
from workspace import delete_project

log = logging.getLogger('charter.import')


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
    """Create one project from ``item``. Never raises: a failure removes the half-made project and sets ``error``."""
    name = unique_name(item.name, existing)
    pid = None
    try:
        def tags():
            remember_tags(item.tags)
            return list(item.tags)

        pid = create_project(name, tags=tags, links=item.links)
        path = root() / pid
        notes = note_repo()
        for note in item.notes:
            notes.create(path, note['title'], note['body'], created=note['created'])
        if item.details:
            notes.create(path, DETAILS_TITLE, item.details)
        if item.tasks:
            issue_tracker().import_issues(path, item.tasks)
            issue_syncer().sync(path, time())
        existing.add(name.casefold())
        return Result(item.index, name, pid, notes=len(item.notes) + bool(item.details), tasks=len(item.tasks),
                      warnings=list(item.warnings))
    except Exception as exc:
        if not isinstance(exc, DomainError):
            log.exception('Importing %r failed', item.name)
        if pid:
            try:
                delete_project(root() / pid)
            except Exception:
                log.exception('Could not remove the half-made project %s', pid)
        message = exc.message if isinstance(exc, DomainError) and exc.message else 'The project could not be created.'
        return Result(item.index, name, None, warnings=list(item.warnings), error=message)
