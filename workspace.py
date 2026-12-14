"""Whole-project operations on the data directory, with no Flask dependency."""
import logging
import shutil
import time
from uuid import uuid4

from errors import NotFound, StorageError
from storage import lock

log = logging.getLogger('charter.workspace')
TRASH_PREFIX = '.deleting-'


def _files(folder, pattern='*'):
    return [f for f in folder.glob(pattern) if f.is_file() and not f.is_symlink() and not f.name.startswith('.')]


def project_stats(path, snapshots):
    """What deleting this project would remove, for the confirmation page."""
    issues = [i for i in snapshots.read(path)['items'] if i.get('status') != 'tombstone']
    return dict(notes=len(_files(path / 'notes', '*.md')), documents=len(_files(path / 'docs')),
                issues=len(issues))


def _remove_tree(trash):
    """rmtree, retried once: a writer that was mid-request can add a file while the tree is being walked."""
    try:
        shutil.rmtree(trash)
    except OSError:
        time.sleep(0.2)
        shutil.rmtree(trash)


def delete_project(path):
    """Permanently remove a project folder: its notes, documents and task tracker.

    While no sync is writing, the folder is renamed to a hidden ``.deleting-*`` name, so the project leaves every
    listing at once. Then the tree is removed. Symlinks inside the project are unlinked, never followed.
    """
    trash = path.with_name(f'{TRASH_PREFIX}{path.name}-{uuid4().hex[:8]}')
    try:
        with lock(path, '.issue-sync.lock'), lock(path):
            path.rename(trash)
    except FileNotFoundError:
        raise NotFound() from None            # deleted by someone else a moment ago
    try:
        _remove_tree(trash)
    except OSError as exc:
        log.exception('Could not fully remove %s', trash)
        raise StorageError(f'The project was removed from Charter, but its folder could not be fully deleted. '
                           f'Delete {trash.name} from the data directory by hand, or restart Charter to retry. '
                           f'({exc.strerror})') from exc


def sweep_onboarding(data_dir, max_age=3600, now=None):
    """Remove ``.onboard-*`` scratch folders a crash left behind. Only ones older than ``max_age`` seconds are
    touched, because another request may be building a project in a fresh one right now."""
    now = time.time() if now is None else now
    swept = 0
    for leftover in data_dir.glob('.onboard-*'):
        try:
            if leftover.is_dir() and not leftover.is_symlink() and now - leftover.stat().st_mtime > max_age:
                shutil.rmtree(leftover)
                swept += 1
        except OSError:
            log.warning('Could not remove leftover %s; will retry at the next start', leftover.name)
    return swept


def sweep_deleted(data_dir):
    """Finish removals that failed earlier. Only folders this module renamed are touched."""
    swept = 0
    for leftover in data_dir.glob(TRASH_PREFIX + '*'):
        if leftover.is_dir() and not leftover.is_symlink():
            try:
                shutil.rmtree(leftover)
                swept += 1
            except OSError:
                log.warning('Could not remove leftover %s; will retry at the next start', leftover.name)
    return swept
