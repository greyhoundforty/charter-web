import json
import re
import stat

import pytest

import workspaces

GOOD = 'a' * 32


def test_user_id_is_stable_hex_and_distinct():
    uid = workspaces.user_id('sub-123')
    assert re.fullmatch(r'[0-9a-f]{32}', uid) and uid == workspaces.user_id('sub-123')
    assert uid != workspaces.user_id('sub-124') and uid != workspaces.user_id('SUB-123')
    assert 'sub' not in uid


@pytest.mark.parametrize('uid', ['..', 'a/b', '../' + 'a' * 29, 'A' * 32, 'a' * 31, 'a' * 33, '', 'g' * 32, ' ' * 32,
                                 'a' * 31 + '\n', None, 5])
def test_workspace_dir_refuses_bad_ids(tmp_path, uid):
    with pytest.raises(ValueError):
        workspaces.workspace_dir(tmp_path, uid)


def test_workspace_dir_is_under_users(tmp_path):
    assert workspaces.workspace_dir(tmp_path, GOOD) == tmp_path / 'users' / GOOD


def test_ensure_workspace_creates_private_folder_and_profile(tmp_path):
    path = workspaces.ensure_workspace(tmp_path, GOOD, 'sam@example.org', 'Sam')
    assert path == tmp_path / 'users' / GOOD and path.is_dir()
    assert stat.S_IMODE(path.stat().st_mode) == 0o700
    profile = json.loads((path / 'profile.json').read_text())
    assert profile['email'] == 'sam@example.org' and profile['name'] == 'Sam'
    assert profile['first_seen'] == profile['last_seen']


def test_profile_keeps_first_seen_and_updates_last_seen(tmp_path, monkeypatch):
    stamps = iter(['2026-12-01T10:00:00+00:00', '2026-12-09T10:00:00+00:00'])
    monkeypatch.setattr(workspaces, 'now', lambda: next(stamps))
    workspaces.ensure_workspace(tmp_path, GOOD, 'sam@example.org', 'Sam')
    workspaces.ensure_workspace(tmp_path, GOOD, 'sam@new.example.org', 'Samuel')
    profile = json.loads((tmp_path / 'users' / GOOD / 'profile.json').read_text())
    assert profile == dict(email='sam@new.example.org', name='Samuel', first_seen='2026-12-01T10:00:00+00:00',
                           last_seen='2026-12-09T10:00:00+00:00')


def test_ensure_workspace_refuses_bad_ids(tmp_path):
    with pytest.raises(ValueError):
        workspaces.ensure_workspace(tmp_path, '../x', 'a@b.c', 'A')
    assert not (tmp_path / 'users').exists()


def test_roots_when_not_hosted(tmp_path):
    (tmp_path / 'users' / GOOD).mkdir(parents=True)
    assert workspaces.workspace_roots(tmp_path, hosted=False) == [tmp_path]


def test_roots_when_hosted_ignore_junk_and_symlinks(tmp_path):
    users = tmp_path / 'users'
    users.mkdir()
    (users / ('b' * 32)).mkdir()
    (users / GOOD).mkdir()
    (users / 'not-an-id').mkdir()
    (users / ('C' * 32)).mkdir()                                     # uppercase: not an id
    (users / ('d' * 32)).write_text('a file, not a folder')
    outside = tmp_path / 'elsewhere'
    outside.mkdir()
    (users / ('e' * 32)).symlink_to(outside)
    assert workspaces.workspace_roots(tmp_path, hosted=True) == [users / GOOD, users / ('b' * 32)]


def test_roots_when_hosted_with_nobody_yet(tmp_path):
    assert workspaces.workspace_roots(tmp_path, hosted=True) == []
