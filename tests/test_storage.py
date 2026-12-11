import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from storage import JsonDoc


def test_default_when_missing(tmp_path):
    doc = JsonDoc(tmp_path / 'a.json', default={})
    assert doc.read() == {}
    doc.read()['x'] = 1                      # the default is copied, never shared
    assert doc.read() == {}


def test_missing_without_default_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        JsonDoc(tmp_path / 'a.json').read()


def test_edit_creates_and_persists_with_stable_format(tmp_path):
    path = tmp_path / 'a.json'
    with JsonDoc(path, default={}).edit() as data:
        data['k'] = 'v'
    assert path.read_text() == json.dumps({'k': 'v'}, indent=2) + '\n'


def test_exception_in_edit_discards_changes(tmp_path):
    doc = JsonDoc(tmp_path / 'a.json', default={})
    doc.write({'k': 1})
    with pytest.raises(RuntimeError), doc.edit() as data:
        data['k'] = 2
        raise RuntimeError
    assert doc.read() == {'k': 1}


def test_unchanged_edit_does_not_rewrite(tmp_path):
    doc = JsonDoc(tmp_path / 'a.json', default={})
    doc.write({'k': 1})
    inode = doc.path.stat().st_ino
    with doc.edit() as data:
        data['k'] = 1
    assert doc.path.stat().st_ino == inode   # atomic_write would have replaced the file


def test_concurrent_edits_do_not_lose_updates(tmp_path):
    doc = JsonDoc(tmp_path / 'counter.json', default={'n': 0})

    def bump(_):
        with doc.edit() as data:
            data['n'] += 1
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(bump, range(40)))
    assert doc.read() == {'n': 40}
