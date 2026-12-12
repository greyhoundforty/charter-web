# Charter: Architecture Analysis

> **Status:** revised 11 December 2026, after the refactor it recommended. The first version of this document
> (commit `9f4a3de`) analysed the code before anything changed. This one describes the code as it is now, records what
> became of each recommendation, and lists what is still worth doing. Every number below was measured on the current tree.

## 1. Summary

Charter is a single-user, local, folder-backed Flask application for tracking client engagements: links, tags, notes,
documents, [Beads](https://github.com/gastownhall/beads) tasks, an issues dashboard, and a per-project calendar.

| | At the first analysis | Now |
|---|---|---|
| Application code | `app.py` 541 lines + `bob_client.py` 70 | 7 modules with no Flask import (675 lines), a 7-file web layer (560 lines), and a 66-line `app.py` plus a 9-line `wsgi.py` |
| Largest module | 541 lines, eight responsibilities | 180 lines (`beads.py`), one responsibility |
| Tests | 2 long scripts, run only inside Docker | 372 tests in 19 files (2,596 lines), runnable with `pytest` |
| Tooling | none | ruff (E, F, W, I, B at 120 columns), pytest, `pyproject.toml`, GitHub Actions CI (lint and tests on Python 3.12 and 3.13, plus a Docker build that is started and used) |
| Entry points | `app:app`, a module that created directories on import | `create_app(settings, tracker)` and `wsgi.py` |
| Integrations | Beads and Bob tangled into the views | Beads behind `beads.py`; Bob removed |
| Features | projects, links, tags, notes, documents, tasks, issues dashboard, Bob chats | the same minus Bob, plus project deletion, the engagements calendar, collapsed project cards, a Host allowlist and security headers |

**Verdict.** The structural problems the first analysis found are fixed: layering, duplicated persistence idioms,
`abort()` in helpers, import-time side effects, module-global scheduler state, and untestable views. The four items this
document called "do before sharing widely" are also done and verified (section 6): security headers, a tolerant notes
listing, templates compiled at startup, and CI. What remains is smaller and mostly about shape: two workflows still live
in views, the templates are dense, and there are almost no type hints.

### Meetings (added after the last revision)

`meetings.py` imports the daily files that a Power Automate flow writes to OneDrive, with no Flask import and no network
access. `MeetingStore` keeps meetings and the user's choices under `data/.meetings/`, `suggest()` proposes a project (a
suggestion is never applied without a click), and `MeetingImporter` runs on the same timer pattern as `IssueSyncer`. A
whole-branch review before merging found nine real problems, all fixed with tests: one bad file stopped all imports, a
failed read was recorded as done, UTC times landed on the wrong day, a double press made two tasks, and an invite's
agenda could load a tracking image from a note. The lesson for the next integration is to treat every field of an
outside file as hostile and to test the time zone first.

## 2. The system today

```
charter-web/
├── app.py            Settings + create_app() + the configure-trackers command            (63 lines)
├── wsgi.py           server entry point: create_app(background_sync=True)
├── beads.py          BeadsCLI, IssueSnapshots, IssueSyncer; no Flask import             (180)
├── meetings.py       Outlook meetings import, store and suggestions; no Flask
├── engagements.py    calendar logic: pure functions over the saved task list; no Flask   (178)
├── notes.py          note file format + NoteRepo; no Flask                               (75)
├── workspace.py      project statistics and safe deletion; no Flask                      (65)
├── storage.py        atomic_write, lock, JsonDoc; no Flask                               (73)
├── ids.py            slug / hex32 patterns and URL converters                            (27)
├── errors.py         DomainError hierarchy (carries an HTTP status, imports no Flask)    (37)
├── web/              one blueprint per area + shared helpers                             (528)
│   ├── __init__.py   host + origin checks, template filters, error pages
│   ├── common.py     form/project helpers and access to the app's services
│   └── projects.py  tags.py  notes.py  docs.py  issues.py
├── templates/        16 server-rendered templates, with partials and a macros file
├── static/           style.css, one small script (issue-refresh.js), icons
└── tests/            unit tests with fakes, web tests, real-bd integration tests
```

Dependencies point one way: `web` calls the Flask-free modules, and they never import `web`. That is why almost all
behaviour can be tested without a request.

```
Browser ──HTTP──▶ web/ view
                   │  before_request: Host allowlist, then Origin check
                   │  validate input ─▶ DomainError ─▶ one handler ─▶ the matching HTTP error page
                   ├─ reads  ─▶ JSON and Markdown files (JsonDoc, NoteRepo)
                   │         ─▶ the saved task list (.charter-issues.json); a page never runs bd
                   ├─ writes ─▶ lock ─▶ atomic write
                   │         ─▶ IssueSyncer.change(): bd write, then merge its answer into the saved list
                   └─ render_template ─▶ templates (partials, macros)

wsgi.py ─▶ IssueSyncer thread: every 5 minutes, per-project lock, re-checks freshness under the lock
           ─▶ BeadsCLI ─▶ bd ─▶ saved task list
```

## 3. What became of the original recommendations

| # | Recommendation | Outcome | Commit |
|---|---|---|---|
| 1 | Tooling: ruff, pytest, `pyproject.toml` | Done. Lint is clean and 372 tests run in about 90 s | `1661a32` |
| 2 | `create_app()` and typed `Settings` | Done. A `Routes` collector bridged the gap until step 8 | `1dceaac` |
| 3 | Domain errors instead of `abort()` | Done. One handler maps them to the matching werkzeug error, so pages and messages are unchanged | `69fc5e8` |
| 4 | A storage seam for locked JSON edits | Done as `JsonDoc.edit()`, which also skips the write when nothing changed | `f04ae7c` |
| 5 | URL converters for IDs | Done. IDs from forms are still validated where they are used, because converters only see URLs | `b332d50` |
| 6 | A Flask-free Beads adapter and an owned sync component | Done. Background sync is opt-in and started by `wsgi.py`, not by a GET | `23f8707` |
| 7 | `ChatService` and a layered Bob client | Done, then **removed** with the whole Bob integration: replies took up to 90 s and Bob runs on the same machine | `dd8854b`, `36546b4` |
| 8 | Blueprints and template partials | Done. Added `?partial=1` so the dashboard refresh fetches only the changed fragment | `38c9130` |
| 9 | Decide on asynchronous chat replies | Moot once Bob was removed | |

Where the result differs from the proposal, on purpose:

- **Flat modules, not a `charter/` package.** Fewer moving parts for the Docker `COPY` list and for readers; the boundary
  is the file.
- **No `Protocol` classes for the ports.** `create_app(settings, tracker=...)` takes any object with the right methods
  and the tests use fakes. A `Protocol` would document the seam better (recommendation P2-2).
- **Domain objects are still plain dicts.** Typed models were proposed; at this size they would add ceremony without
  catching real bugs yet.
- **No DI framework.** The services hang off `app.extensions['charter']`.

## 4. Findings by abstraction level, as of now

### 4.1 Layering: fixed, with two workflows still in the web layer

`app.py` no longer does anything but build the app. The business logic now sits in modules that import no Flask:
tasks and sync (`beads.py`), the calendar (`engagements.py`), notes, deletion, storage. Two workflows remain in views:

- **Onboarding a new project** is about 22 lines in `web/projects.py::new`: slug and ID generation, the scratch
  directory, copying the link template, initialising the tracker, writing `project.json`, the first snapshot, and the
  atomic rename. It is correct and well tested, but it can only be exercised through a request.
- **Tags** (`web/tags.py`) mix tag rules (normalisation, the default documentation URL, the shared directory file) with
  form handling, and `projects.py` imports from it. Links have the same shape (`links_from_form`).

### 4.2 Persistence: one idiom, with a read cost

Every write goes through `atomic_write` (temporary file, then `os.replace`). Read-modify-write goes through
`JsonDoc.edit()` under the directory's `.lock`. Lock order is `.issue-sync.lock`, then `.lock`, and nothing takes them the
other way round. Deletion renames the folder to a hidden `.deleting-…` name under both locks, then removes it, never
following symlinks, and a startup sweep finishes any removal that failed.

Still true:

- **Reading is O(projects) per page view.** The index reads two small JSON files per project; the notes tab parses every
  note; the calendar rebuilds its items from the saved task list on each view. All are fine at tens of projects and
  hundreds of tasks, and none is cached.
- **Damaged notes are tolerated, not fatal.** (Fixed in `0b4fd96` and `32754ad`; the first revision of this document
  reproduced a 500 from one hand-edited note.) A file that cannot be read is listed last as an "Unreadable note" that
  names the file; opening or saving it is a clear error, never a traceback, and the file is never overwritten. Timestamps
  that are not text count as missing, so such a note still lists, opens and is healed by saving. Eleven kinds of damage
  are tested, including invalid UTF-8, a 5,000-digit integer and a header nested 200,000 deep.
- **`fcntl.flock` is POSIX-only and unreliable on some network file systems.** The README already warns about SSHFS.

### 4.3 Request handling: thin, but not uniformly

Handlers are short and call helpers. Handler-to-handler calls and GET side effects are gone. All handlers validate IDs
that come from forms; the calendar redirect is built only from parsed dates. The remaining weight is in
`projects.new` (above) and `issues.dashboard`, which builds its row list inline.

### 4.4 Integrations: one left, and it is isolated

Beads is behind `BeadsCLI` (a thin wrapper that raises one error type), `IssueSnapshots` (the saved list) and `IssueSyncer`
(refresh and write-through). Pages never run `bd`; a failing tracker keeps its last good list and is flagged. The adapter
is where `bd`'s output format is parsed, so a change in `bd` would break one module, and `tests/test_beads.py` pins the
command lines. The `bd` version is pinned (1.3.0) in the Dockerfile with a checksum.

Date handling deserves a note. `bd` reads a date-only `--due` in the process's local time zone, so the calendar converts
stored instants with the same zone (`engagements.local_day`). This is checked against the real `bd` in UTC, New York and
Auckland, and inside the Docker image. Changing the server's zone later shifts existing due dates by a day; the README says so.

### 4.5 Presentation: structured, still dense

Blueprints, a macros file and partials replaced the single `base.html`. The refresh script now fetches a fragment instead
of a whole page. Remaining issues: 28 of 199 template lines are over 200 characters (the longest is 834, in
`project.html`), which makes diffs and review hard; three inline `style=` attributes remain (the icon mask and the strip
bars), which also rules out a strict Content-Security-Policy without refactoring them into classes; and the calendar and
card CSS lives in one long `style.css`.

### 4.6 Tests, tooling and delivery

372 tests in 19 files: 76 unit tests of the calendar, 66 of its web behaviour (including real-`bd` runs in three time
zones), 48 for damaged notes, 34 for deletion, 31 for the project cards, 15 for the security headers, 8 packaging
guards, 7 for template preloading, and the rest for storage, notes, Beads, errors, IDs and sync. Several guard against
drift: between code and stylesheet (the colour palette), between code and templates (every `url_for` names a real
endpoint), and between the files that build and ship the app (below). Reviewers found real defects in nearly every
feature, and each fix got a test that fails without it.

**CI** (`.github/workflows/ci.yml`, `9a2fe30`) has two jobs, with read-only permissions. *Lint and test* runs ruff and the
whole suite on Python 3.12 and 3.13 with the real `bd` installed from the same checksummed release as the Dockerfile.
*Docker image* builds the image, starts it on a fresh volume, creates a project (which runs `bd init` inside the image as
the unprivileged user), loads the calendar and task tabs, and checks the security headers and the Host allowlist. That job
exists because a module missing from the image's file list builds cleanly and crashes on start, which happened once.
`tests/test_packaging.py` catches that class of mistake in milliseconds, without Docker: every top-level module must be
copied by the Dockerfile and allowed by `.dockerignore`, and CI, the Dockerfile and the README must name the same Beads
version, checksum and Python versions.

Gaps: no coverage measurement, almost no type hints, and `tests/smoke.py` is still one long script. The Docker image is
about 745 MB (it installs `git` and `curl`) and has no `HEALTHCHECK`. The workflow's actions are pinned to major-version
tags, not commit hashes.

### 4.7 Security posture

Charter has no authentication by design: it is for one person on one machine.

| Control | State |
|---|---|
| Listens on loopback only (Compose publishes `127.0.0.1`) | yes |
| Host allowlist (blocks DNS rebinding); extend with `CHARTER_ALLOWED_HOSTS` | yes |
| Origin check on POST | yes, when the browser sends an `Origin` header |
| Path, symlink and ID validation; `secure_filename`; documents served as attachments | yes |
| Markdown renders with raw HTML off; templates autoescape | yes |
| Destructive actions: POST only, confirmation page, symlink-safe, locked | yes |
| CSRF tokens | no (the Host and Origin checks stand in) |
| Security headers on every response: `X-Frame-Options: DENY`, `Content-Security-Policy: frame-ancestors 'none'`, `nosniff`, `Referrer-Policy: same-origin` | yes (`0c24095`) |
| A full Content-Security-Policy | no (three inline `style=` attributes first) |

The headers were added because framing was the one attack the other controls did not stop. A hostile page that knew a
project's ID could frame its delete confirmation page and trick a click on **Delete project permanently**; the click would
come from a form served by Charter itself, so the Host and Origin checks both pass. This was demonstrated, not assumed: a
page on another origin framed a throwaway instance and the delete page rendered; after the change the same page showed a
blank frame and Chrome logged *Framing ... violates the following Content Security Policy directive: "frame-ancestors
'none'". The request has been blocked.* `Referrer-Policy: same-origin` also stops project URLs leaking to the documentation
sites that tags link to.

### 4.8 Operations: two lessons, one fixed

1. **A server left running through an update serves old code with new templates.** Jinja loads each template from disk the
   first time it renders, so a process started before a change fails with `BuildError` on pages it had not yet rendered.
   This caused two 500s during this project. Fixed in `2d7221a`: `wsgi:app` compiles every template at startup
   (16 templates, about 44 ms), so a running server is a consistent snapshot until it is restarted. Reproduced with two real
   servers over the same files and a template changed on disk afterwards: the lazy one returned 500 with the same
   `BuildError`, the preloading one kept returning 200. A template that does not compile now fails at startup, not on a
   request. Preloading is a setting that only `wsgi.py` turns on, so tests and CLI commands stay fast.
2. **Environment matters in ways the code cannot see.** A Docker bind mount under an unshared path becomes an empty
   root-owned folder; the container's time zone defaults to UTC; an inherited stale API variable once overrode a working
   login. The README's troubleshooting table now covers the first two.

## 5. Pros and cons of the current implementation

| Area | Pros | Cons |
|---|---|---|
| **Structure** | Small, flat, one responsibility per module; Flask-free core; `app.py` is 63 lines | Onboarding and tags still live in views |
| **Storage** | Plain files, easy to inspect and back up; atomic writes; one locked-edit idiom; safe deletion with a startup sweep; damaged notes shown as placeholders | Reads are uncached and O(projects); `flock` is POSIX-only |
| **Concurrency** | Documented lock order; optimistic version checks on notes; sync re-checks freshness under a per-project lock | One sync thread per process; stacked deletes can wait behind a slow `bd` call |
| **Domain model** | Rules sit in pure functions that are easy to test | Entities are bare dicts with implicit schemas; almost no type hints |
| **Errors** | One hierarchy, one handler, messages unchanged | Some validation still lives next to `request.form` |
| **Beads integration** | Pages never shell out; failure keeps the last list; adapter is the only parser of `bd` output | Pinned to one `bd` version; no formal interface for the tracker |
| **Calendar** | Pure and thoroughly tested; correct across time zones; hardened against odd data | Rebuilds its items on every view (fine at this scale) |
| **Templates and UI** | Server-rendered, no framework, accessible markup, tested rendering | Very long template lines; three inline styles block a strict CSP |
| **Security** | Loopback, Host allowlist, Origin check, careful path handling, security headers on every response (framing refused, shown in a real browser) | No CSRF tokens; no full CSP yet |
| **Testing** | 372 tests, real-`bd` integration tests, drift guards, guards verified by breaking them on purpose, CI on two Python versions | No coverage number, one monolithic smoke script |
| **Delivery** | Pinned and checksum-verified `bd` in a non-root image; CI builds and uses the image; templates compiled at startup; verified from a fresh clone | Large image, no healthcheck; a restart is still how changes take effect |

## 6. What I would still do, in priority order

Each item is small. The snippets are illustrative, not applied.

### Done since the first revision of this section

The four items that were listed here as "do before sharing widely" are finished, each with tests that fail when the fix
is removed and with evidence from a real run:

| Item | Commit | Evidence |
|---|---|---|
| Security headers, to stop framing of the delete page | `0c24095` | A cross-origin page framed the delete page before; blocked after, with Chrome's own console message |
| A tolerant notes listing | `0b4fd96`, `32754ad` | 48 tests across eleven kinds of damage; a screenshot of the Notes tab with a damaged file; a review found and closed two further gaps (non-text timestamps, `RecursionError`) |
| Compile templates at startup | `2d7221a` | Two real servers over the same files: lazy returned 500, preloading returned 200 |
| CI | `9a2fe30` | The workflow's checks were run locally against the real image; the Beads download and checksum were verified for Linux; the full suite passes on 3.12 and 3.13 |

### P1: structure

1. **Extract onboarding, links and tags** into a Flask-free `ProjectService` (create, edit links, set tags), leaving views
   that only parse the form and render. Tags and links would then be unit-testable like notes.
2. **Write the tracker interface down** as a `typing.Protocol` so `BeadsCLI` and the test fake are checked against it:

   ```python
   class IssueTracker(Protocol):
       def init(self, project: Path) -> None: ...
       def list_all(self, project: Path) -> list[dict]: ...
       def create(self, project: Path, title: str, priority: str, due: str | None = None) -> dict: ...
       def close(self, project: Path, issue_id: str) -> dict: ...
       def set_due(self, project: Path, issue_id: str, due: str | None) -> list[dict]: ...
   ```
3. **Make `issues.dashboard` build its rows in a function** (`dashboard_rows(snapshots, ...)`) that can be tested without a request.

### P2: polish

- Pin the workflow's actions by commit hash and turn on Dependabot for actions, pip and the Docker base image.
- Move the three inline `style=` attributes into classes, then add a full `Content-Security-Policy`.
- Type hints and `mypy` on the Flask-free modules, which are small and stable.
- Break up the long template lines (28 of 199 exceed 200 characters).
- A short-lived cache for the project index if the project count ever reaches the hundreds.
- A `HEALTHCHECK`, and a slimmer image (the build tools and `git` are only needed to install `bd` and for `bd init`).

## 7. Decisions worth remembering

| Decision | Why |
|---|---|
| Plain files, not a database | Backup, inspection and Beads' own per-project databases all work with folders; the data is small. |
| Pages read a saved task list and never run `bd` | Page loads stay fast and a failing tracker cannot break them; writes refresh the list. |
| Background sync only from `wsgi.py` | Tests, the CLI and the dev reloader must not start threads; `--preload` would lose the thread across the fork. |
| Removed the Bob integration | Replies took up to 90 s, held a worker thread, and Bob runs on the same machine anyway. About 1,800 lines went. Existing chat files are left in place. |
| Calendar days in the server's time zone | It is the zone `bd` uses to read a date-only due date, so the two always agree. |
| Project colours from a hash of the ID, clashes resolved oldest first | Stable across machines and when projects are added, and any eight in a row differ. |
| Host allowlist, not just an Origin check | The Origin check compares against the request's own Host header, which a DNS-rebinding page controls. |
| Refuse framing on every response | The delete page is a one-click destructive action served by Charter itself, so the Host and Origin checks cannot see a framing attack. |
| A damaged note is a placeholder, not an error | One hand-edited file must not hide a project's other notes; the placeholder names the file and the file is never overwritten. |
| Compile templates at startup, only in `wsgi:app` | A running server should be a consistent snapshot; tests and CLI commands should not pay for it. |
| CI builds and uses the Docker image | A module missing from the image's file list is invisible to unit tests and fatal in production. |

## 8. What I would still not do

- **A database or ORM.** The folder-per-project layout is a feature.
- **A JavaScript framework or WebSockets.** Server-rendered pages with one refresh script fit a single-user local tool.
- **A dependency-injection framework.** `app.extensions['charter']` is enough at this size.
- **Authentication.** The tool is for one person on one machine. If it ever needs to be shared, put an authenticating
  proxy in front of it rather than building accounts into it.
