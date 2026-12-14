"""One private folder per signed-in person, with no Flask dependency."""
import hashlib
import re
from pathlib import Path

from storage import JsonDoc, now

USER_ID = re.compile(r'[0-9a-f]{32}')


def user_id(sub: str) -> str:
    """A stable folder name for an identity provider's ``sub``: safe in a path, and it does not reveal the e-mail."""
    return hashlib.sha256(sub.encode()).hexdigest()[:32]


def workspace_dir(data_dir: Path, uid: str) -> Path:
    """``<data>/users/<uid>``. Anything but exactly 32 lowercase hex characters is refused, so it cannot escape."""
    if not isinstance(uid, str) or USER_ID.fullmatch(uid) is None:
        raise ValueError('not a workspace id')
    return Path(data_dir) / 'users' / uid


def ensure_workspace(data_dir: Path, uid: str, email: str, name: str) -> Path:
    """Create the person's private folder if needed, and record who they are in ``profile.json``."""
    path = workspace_dir(data_dir, uid)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    with JsonDoc(path / 'profile.json', default={}).edit() as profile:
        stamp = now()
        profile.update(email=email, name=name, first_seen=profile.get('first_seen', stamp), last_seen=stamp)
    return path


def workspace_roots(data_dir: Path, hosted: bool) -> list:
    """Every folder that holds projects: the data folder itself, or in hosted mode each person's workspace."""
    if not hosted:
        return [Path(data_dir)]
    users = Path(data_dir) / 'users'
    if not users.is_dir():
        return []
    return sorted(p for p in users.iterdir()
                  if USER_ID.fullmatch(p.name) and p.is_dir() and not p.is_symlink())
