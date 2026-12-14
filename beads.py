"""Beads issue tracking for Charter, with no Flask dependency.

- BeadsCLI: adapter around the ``bd`` command. Raises TrackerUnavailable on failure.
- IssueSnapshots: per-project JSON cache of the last successful issue listing.
- IssueSyncer: keeps snapshots fresh (periodic thread, manual sync) and applies writes.

Web requests only ever read snapshots; ``bd`` runs on writes and in the sync paths.
"""
import json
import logging
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock, Thread
from time import time

from errors import TrackerUnavailable
from storage import atomic_write, lock, now, read_json

PRIORITIES = ('0', '1', '2', '3', '4')
default_log = logging.getLogger('charter.beads')


def configure_tracker(path):
    """Give the tracker directory its own Git repository and a maintainer role."""
    # A nested Git repository keeps Beads configuration local to this project,
    # including when the host storage directory lives inside the Charter checkout.
    if not (path / '.git').exists():
        subprocess.run(['git', 'init', '--quiet'], cwd=path, check=True)
    role = subprocess.run(['git', 'config', '--local', '--get', 'beads.role'],
                          cwd=path, stdout=subprocess.DEVNULL)
    if role.returncode == 1:
        subprocess.run(['git', 'config', '--local', 'beads.role', 'maintainer'],
                       cwd=path, check=True)
    else:
        role.check_returncode()


class BeadsCLI:
    """Runs ``bd`` inside ``<project>/tasks``."""

    def __init__(self, binary='bd', timeout=90, logger=default_log):
        self.binary = binary
        self.timeout = timeout
        self.log = logger

    def run(self, project, *args, stdin=None):
        tasks = project / 'tasks'
        result = subprocess.run([self.binary, *args], cwd=tasks, capture_output=True, text=True,
                                timeout=self.timeout, input=stdin,
                                env={**os.environ, 'BEADS_DIR': str(tasks / '.beads'),
                                     'GIT_CEILING_DIRECTORIES': str(tasks.parent)})
        if result.returncode:
            self.log.error('Beads failed: %s', result.stderr)
            raise TrackerUnavailable('The task tracker could not finish this operation. Please retry.')
        return result.stdout

    def init(self, project):
        configure_tracker(project / 'tasks')
        self.run(project, 'init', '--quiet', '--non-interactive', '--skip-hooks', '--skip-agents', '-p', 'task')

    def import_issues(self, project, rows):
        """Add tasks from rows (dicts in ``bd``'s JSONL shape). Their created, closed and due dates are kept."""
        self.run(project, 'import', '-', stdin=''.join(json.dumps(row) + '\n' for row in rows))

    def list_all(self, project):
        return json.loads(self.run(project, 'list', '--all', '--limit', '0', '--json')) or []

    def create(self, project, title, priority, due=None):
        args = ['create', '--type=task', '--priority=' + priority, '--title=' + title]
        if due:
            args.append('--due=' + due)
        return json.loads(self.run(project, *args, '--json'))

    def set_due(self, project, issue_id, due):
        """Set a task's due date (``YYYY-MM-DD``), or clear it with None. Returns the updated issues."""
        return json.loads(self.run(project, 'update', issue_id, '--due', due or '', '--json'))

    def close(self, project, issue_id):
        return json.loads(self.run(project, 'close', issue_id, '--json'))


class IssueSnapshots:
    """The last known issue list per project, stored as ``.charter-issues.json``."""

    FILE = '.charter-issues.json'

    def read(self, project):
        try:
            return read_json(project / self.FILE)
        except (FileNotFoundError, ValueError):
            return dict(items=[], synced=None, attempted=0, failed=False)

    def write(self, project, snapshot):
        atomic_write(project / self.FILE, json.dumps(snapshot))

    def save(self, project, items):
        self.write(project, dict(items=items, synced=now(), attempted=time(), failed=False))

    def mark_failed(self, project, snapshot):
        snapshot.update(attempted=time(), failed=True)
        self.write(project, snapshot)


class IssueSyncer:
    """Refreshes snapshots from the tracker and keeps them current after writes.

    ``projects`` returns the project directories to sync. Locking is per project (``.issue-sync.lock``)
    and re-checks freshness under the lock, so several processes can run a syncer safely.
    """

    def __init__(self, tracker, snapshots, projects, interval=300, readers=3, logger=default_log):
        self.tracker = tracker
        self.snapshots = snapshots
        self.projects = projects
        self.interval = interval
        self.log = logger
        self._pool = ThreadPoolExecutor(max_workers=readers)
        self._stop = Event()
        self._start_lock = Lock()
        self._thread = None

    def sync(self, project, requested):
        """Refresh one project unless a sync at or after ``requested`` already ran."""
        try:
            with lock(project, '.issue-sync.lock'):
                snapshot = self.snapshots.read(project)
                if snapshot['attempted'] >= requested:
                    return
                try:
                    items = self.tracker.list_all(project)
                except (TrackerUnavailable, subprocess.TimeoutExpired, OSError, ValueError):
                    if project.is_dir():
                        self.log.exception('Issue sync failed for %s', project.name)
                        self.snapshots.mark_failed(project, snapshot)
                else:
                    self.snapshots.save(project, items)
        except FileNotFoundError:
            if project.is_dir():
                raise            # a real error; only a project deleted mid-sync is ignored

    def sync_all(self, projects, requested):
        futures = [self._pool.submit(self.sync, project, requested) for project in projects]
        for future in futures:
            future.result()

    def change(self, project, action):
        """Run a tracker write and fold its result into the snapshot."""
        with lock(project, '.issue-sync.lock'):
            result = action()
            snapshot = self.snapshots.read(project)
            if snapshot['synced']:
                updates = result if isinstance(result, list) else [result]
                items = {i['id']: i for i in snapshot['items']}
                items.update((i['id'], i) for i in updates)
                snapshot['items'] = list(items.values())
                self.snapshots.write(project, snapshot)
        if not snapshot['synced']:
            self.sync(project, time())

    def start(self):
        """Start the periodic thread. Idempotent, and safe to call again after stop()."""
        with self._start_lock:
            if self._thread is None:
                self._stop.clear()
                self._thread = Thread(target=self._loop, name='charter-issue-sync', daemon=True)
                self._thread.start()

    def stop(self, timeout=5):
        """Stop the periodic thread. Manual sync() / sync_all() keep working."""
        with self._start_lock:
            self._stop.set()
            thread, self._thread = self._thread, None
        if thread:
            thread.join(timeout)

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.sync_all(self.projects(), time() - self.interval)
            except Exception:
                if not self._stop.is_set():
                    self.log.exception('Periodic issue sync could not finish')
            self._stop.wait(self.interval)
