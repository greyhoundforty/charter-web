# Development

This is for people changing Charter. To use it, see the [README](../README.md).

## Running the checks

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
.venv/bin/ruff check .
```

The suite takes about a minute and a half. Tests marked `integration` run the real Beads CLI (`bd` must be on your `PATH`); the rest use a fake tracker and run in milliseconds. Skip the slow ones with `-m "not integration"`.

`tests/smoke.py` is a long end-to-end script against real Beads databases. `tests/test_scripts.py` runs it under pytest in its own interpreter.

Lint settings (ruff, 120 columns) and pytest settings are in `pyproject.toml`.

## Continuous integration

`.github/workflows/ci.yml` runs on every push to `main` and every pull request, with read-only permissions, and cancels a run that a newer push supersedes.

- **Lint and test** runs `ruff check .` and `python -m pytest` on Python 3.12 and 3.13. It installs the same Beads release as the Dockerfile, checked against the same SHA-256, so the integration tests run for real.
- **Docker image** builds the image, starts it with a fresh data volume, and checks that the home page loads, a project can be created (which runs `bd init` inside the image), the Engagements and Tasks tabs render, responses carry the security headers, and a foreign `Host` is refused. It exists because a module missing from the image's file list builds fine and crashes on start.

`tests/test_packaging.py` keeps the pieces in step without needing Docker: every top-level module must be copied by the Dockerfile and allowed by `.dockerignore`, CI must pin the same Beads version and checksum as the Dockerfile and the README, and the Python versions in the workflow must match the README. When you upgrade Beads, change the Dockerfile, `.github/workflows/ci.yml` and the README together, and that test will tell you if you missed one.

## How it is put together

Charter is a Flask application with no database server. Each project is a folder of plain files, and its tasks live in a [Beads](https://github.com/gastownhall/beads) database inside that folder.

| Path | Role |
|---|---|
| `app.py` | `Settings` and the `create_app()` factory. Also the `flask configure-trackers` command. |
| `wsgi.py` | The server entry point. Turns on the background task sync. Tests and CLI commands use `create_app()` directly and start no threads. |
| `web/` | The web layer, one blueprint per area: `projects`, `tags`, `notes`, `docs`, `issues` (the Task Dashboard and the task actions; the name predates the rename), `meetings`. `web/common.py` holds form and project helpers, and `web/__init__.py` holds the host and origin checks, template filters and error pages. |
| `beads.py` | Everything about tasks, with no Flask: `BeadsCLI` (a thin wrapper around `bd`), `IssueSnapshots` (the saved task list per project) and `IssueSyncer` (background and manual refresh, and write-through). |
| `auth.py`, `workspaces.py`, `web/auth.py` | Hosted mode. `auth.py` (no Flask): the settings (`CHARTER_REQUIRE_AUTH` fails closed), `identity_from_claims` (the allow-list and `email_verified`), `safe_next` (where to go after sign-in), and `AuthlibOIDC`. `workspaces.py` (no Flask): the per-person folder id and `workspace_roots`. `web/auth.py`: login, callback, logout, healthz, and the guard that also re-checks the allow-list on every request. `web.common.root()` is the single seam: in hosted mode it returns the signed-in person's folder, and raises when nobody is signed in. `tests/test_hosted_isolation.py` walks every route that takes a project id to prove one person cannot reach another's project, and checks the other routes by hand; it was checked by deliberately breaking `root()`. `tests/test_authlib_finish.py` runs the real Authlib client against a stub provider that signs real RS256 tokens. |
| `importer.py` | Importing from the macOS Charter app, with no Flask: `load` validates an export file, `map_project` turns one project into what this app stores (warnings and problems, never a crash), and `Stage` keeps an upload on disk between the preview and the confirmation. `web/imports.py` holds the pages and `import_project`, which creates one project and undoes it if anything fails. `urls.py` is the shared address check. `tests/fixtures/charter-app-export.json` is a real (older-format) export. |
| `meetings.py` | Meetings from the daily OneDrive files: parse and validate a file, store meetings and the user's project choices under `data/.meetings/`, suggest a project, and a background importer. |
| `engagements.py` | The calendar: pure functions that place tasks on days, build the month grid and 12-month strip, and compute the headline numbers. |
| `notes.py` | The note file format and `NoteRepo`. |
| `workspace.py` | Whole-project operations: counting what a project holds, and deleting it safely. |
| `storage.py` | Atomic writes, file locks and `JsonDoc`, a locked read-modify-write of one JSON file. |
| `ids.py` | The `slug` and `hex32` URL converters and their patterns. |
| `errors.py` | Domain errors. They carry an HTTP status and never import Flask. The web layer turns them into error pages. |
| `templates/`, `static/` | Server-rendered pages. The only JavaScript is `static/issue-refresh.js`, which refreshes the Task Dashboard. |
| `seed/links.json` | The link fields a new project starts with. |

Dependencies point one way: `web` uses the Flask-free modules, and those never import `web`. That is why most behaviour can be tested without a request.

### Tasks: reads are cheap, writes go through the syncer

Pages never run `bd`. They read `.charter-issues.json`, a saved copy of the project's task list. Writes (add, close, schedule) call `bd` and fold its answer into the saved copy. `IssueSyncer` also refreshes every project every five minutes and on **Sync now**. It takes a per-project lock and re-checks freshness under it, so several processes can run one safely. A tracker that fails keeps its last good list and is flagged on the dashboard.

### Files, locks and atomicity

- Every write goes through `storage.atomic_write` (write a temporary file, then `os.replace`), so a reader never sees half a file.
- Read-modify-write of a JSON file goes through `JsonDoc.edit()`, which holds the directory's `.lock` and skips the write if nothing changed.
- Lock order is `.issue-sync.lock`, then `.lock`. Nothing takes them the other way round.
- Deleting a project renames its folder to a hidden `.deleting-…` name under both locks, then removes it, and never follows symlinks.
- IDs that arrive in a URL are validated by the `slug` and `hex32` converters. IDs that arrive in a form are validated where they are used.

### Dates

The calendar shows calendar days in the server's time zone. `bd` reads a date-only `--due` in the same zone, so the two agree wherever the server runs. `tests/test_engagements_web.py` checks this against the real `bd` in UTC, New York and Auckland.

## Restarting during development

Code is loaded once. `wsgi:app` also compiles every template at startup (`Settings.preload_templates`), so a running server is a consistent snapshot of the code and templates it started with, and a template edited afterwards is ignored until you restart. Without it, templates are read from disk the first time each page renders, and a server left running through an update can fail with a mix of old code and new templates. A template that does not compile fails at startup instead of on a request. See "Updating and restarting" in the README.

## This repository's own issues

Charter's development issues are tracked with Beads in `.beads/`. That is separate from the per-project task lists under `data/`, which are your users' data and are never committed.

The issue database is stored in this repository's GitHub remote under the hidden ref `refs/dolt/data`, plus a `__dolt_remote_info__` branch that you should leave alone. It does not appear in a normal checkout. `.beads/config.yaml` records the remote as `sync.remote`.

```sh
bd bootstrap     # on a fresh clone: restore the issue database from the remote
bd sync          # pull, check for conflicts, and push
bd dolt push     # publish after you finish work; nothing pushes automatically
```

`.beads/issues.jsonl` is a readable export of the same issues. `bd bootstrap` falls back to it when no Dolt data is found, and `bd init --from-jsonl --prefix charter` restores from it directly. Refresh it with `bd export -o .beads/issues.jsonl` and commit the result. Do not commit `.beads/embeddeddolt/`.
