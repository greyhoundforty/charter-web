"""Server entry point: ``gunicorn wsgi:app``.

Unlike ``create_app()`` used by tests and ``flask`` CLI commands, this turns on the background issue sync and compiles
all templates at startup.
Do not use ``--preload``: the sync thread would start in the gunicorn master and not survive the fork.
"""
from app import Settings, create_app

app = create_app(Settings.from_env(background_sync=True, preload_templates=True))
