"""Importing projects from the macOS Charter app's JSON export, with no Flask dependency.

- load: read and validate an export file.
- map_project: turn one exported project into what this app stores.
- Stage: keep an uploaded file on disk between the preview and the confirmation.
"""
import json
from dataclasses import dataclass

from errors import ValidationError

SUPPORTED_VERSION = '1'
MAX_PROJECTS = 500


@dataclass(frozen=True)
class Bundle:
    exported: str
    projects: list


def load(data: bytes) -> Bundle:
    """The projects in an export file. Anything that is not a usable export is a ValidationError."""
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ValidationError('The file is not text (UTF-8), so it cannot be a Charter export.') from None
    try:
        doc = json.loads(text)
    except RecursionError:
        raise ValidationError('The file is nested too deeply to be a Charter export.') from None
    except ValueError:
        raise ValidationError('The file is not valid JSON.') from None
    if not isinstance(doc, dict):
        raise ValidationError('This does not look like a Charter for macOS export.')
    version = doc.get('exportVersion')
    if version != SUPPORTED_VERSION:
        raise ValidationError(f'This export has version {version!r}; only version "{SUPPORTED_VERSION}" is supported.')
    projects = doc.get('projects')
    if not isinstance(projects, list):
        raise ValidationError('The export has no list of projects.')
    if len(projects) > MAX_PROJECTS:
        raise ValidationError(f'The export has {len(projects)} projects; the limit is {MAX_PROJECTS}.')
    exported = doc.get('exportDate')
    return Bundle(exported=exported if isinstance(exported, str) else '',
                  projects=[p for p in projects if isinstance(p, dict)])
