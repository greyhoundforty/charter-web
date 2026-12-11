"""File-backed JSON storage primitives: atomic writes, advisory locks, locked read-modify-write."""
import copy
import fcntl
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from tempfile import NamedTemporaryFile


def now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def display_time(value):
    """An ISO timestamp as shown to people, in UTC."""
    return datetime.fromisoformat(value).strftime('%b %d, %Y · %H:%M:%S UTC')


def read_json(path):
    return json.loads(path.read_text())


def atomic_write(path, content):
    with NamedTemporaryFile(dir=path.parent, delete=False, mode='w') as file:
        file.write(content)
    os.replace(file.name, path)


@contextmanager
def lock(path, filename='.lock'):
    with (path / filename).open('a') as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


def dump(data):
    return json.dumps(data, indent=2) + '\n'


class JsonDoc:
    """One JSON file. ``edit()`` is a locked, atomic read-modify-write.

    The document is rewritten only when the body finishes without raising and the data changed.
    Locks use ``.lock`` in the file's directory, shared with other writers of that directory.
    """

    def __init__(self, path, default=None):
        self.path = path
        self.default = default

    def exists(self):
        return self.path.exists()

    def read(self):
        try:
            return read_json(self.path)
        except FileNotFoundError:
            if self.default is None:
                raise
            return copy.deepcopy(self.default)

    def write(self, data):
        atomic_write(self.path, dump(data))

    @contextmanager
    def edit(self):
        with lock(self.path.parent):
            data = self.read()
            before = dump(data)
            yield data
            if dump(data) != before:
                atomic_write(self.path, dump(data))
