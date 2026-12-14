"""Application factory and settings. Request handling lives in the ``web`` package."""
import os
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

import web
from auth import SESSION_HOURS, AuthlibOIDC, HostedSettings, hosted_settings_from_env
from beads import BeadsCLI, IssueSnapshots, IssueSyncer, configure_tracker
from ids import register as register_converters
from meetings import MeetingImporter, MeetingStore
from notes import NoteRepo
from web.common import all_project_paths
from workspace import sweep_deleted, sweep_onboarding
from workspaces import workspace_roots

LOCAL_HOSTS = ('localhost', '127.0.0.1', '::1')


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    sync_seconds: int = 300
    max_upload: int = 25 * 1024 * 1024
    background_sync: bool = False  # the server entry point (wsgi.py) turns this on
    preload_templates: bool = False  # so does this: see web.preload_templates
    allowed_hosts: tuple = LOCAL_HOSTS
    meetings_dir: Path | None = None  # where the Power Automate flow writes the daily meetings files
    hosted: HostedSettings | None = None  # sign-in and a private workspace per person; None for single-user use

    @classmethod
    def from_env(cls, **overrides):
        extra = tuple(h.strip().lower() for h in os.getenv('CHARTER_ALLOWED_HOSTS', '').split(',') if h.strip())
        meetings = os.getenv('CHARTER_MEETINGS_DIR', '').strip()
        meetings_dir = Path(meetings).expanduser().resolve() if meetings else None
        settings = dict(data_dir=Path(os.getenv('CHARTER_DATA', 'data')).resolve(),
                        allowed_hosts=LOCAL_HOSTS + extra, meetings_dir=meetings_dir,
                        hosted=hosted_settings_from_env(os.environ, meetings_dir=meetings_dir))
        return cls(**{**settings, **overrides})


def configure_trackers(data_dir):
    """Set up project-local Git roles for existing Beads trackers."""
    for path in data_dir.iterdir():
        if not path.name.startswith('.') and not path.is_symlink() and (path / 'tasks/.beads').is_dir():
            configure_tracker(path / 'tasks')


def create_app(settings=None, tracker=None, oidc=None):
    settings = settings or Settings.from_env()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    for folder in workspace_roots(settings.data_dir, settings.hosted is not None):
        sweep_deleted(folder)
        sweep_onboarding(folder)
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = settings.max_upload
    app.config['CHARTER'] = settings
    if settings.hosted:
        app.secret_key = settings.hosted.secret_key
        app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
                          PERMANENT_SESSION_LIFETIME=timedelta(hours=SESSION_HOURS),
                          SESSION_REFRESH_EACH_REQUEST=False)        # the cookie keeps its sign-in expiry
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)       # we only listen behind a proxy
        oidc = oidc or AuthlibOIDC(app, settings.hosted)
    cli = tracker or BeadsCLI(logger=app.logger)
    hosted = settings.hosted is not None
    syncer = IssueSyncer(cli, IssueSnapshots(), lambda: all_project_paths(settings.data_dir, hosted),
                         interval=settings.sync_seconds, logger=app.logger)
    store = importer = None
    if settings.meetings_dir:
        store = MeetingStore(settings.data_dir)
        importer = MeetingImporter(store, settings.meetings_dir, interval=settings.sync_seconds, logger=app.logger)
        importer.import_once()
    app.extensions['charter'] = SimpleNamespace(tracker=cli, syncer=syncer, notes=NoteRepo(),
                                                meetings=store, importer=importer, oidc=oidc)
    register_converters(app)
    web.register(app)
    if settings.preload_templates:
        web.preload_templates(app)

    @app.cli.command('configure-trackers')
    def configure_trackers_command():
        """Set up project-local Git roles for existing Beads trackers."""
        for folder in workspace_roots(settings.data_dir, settings.hosted is not None):
            configure_trackers(folder)

    if settings.background_sync:
        syncer.start()  # one thread per process; sync() re-checks freshness under a per-project lock
        if importer:
            importer.start()
    return app
