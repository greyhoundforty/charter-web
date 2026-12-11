# Charter Web: Architecture Analysis

> Scope: design patterns, abstraction levels and structure of the current implementation.
> Analysis only. No source files were changed. All code below is **illustrative**, not tested, and is meant to show direction.
> Note: `CLAUDE.md`, `CRUSH.md` and `CONTEXT.md` do not exist in this repo, so the context comes from `README.md` plus the source.

## 1. What the system is

A single-user, local, folder-backed Flask app for managing client projects. It has four capabilities:

| Capability | Backing store | External process |
|---|---|---|
| Project directory, links, tags | `project.json`, `links.json`, `tags.json` | none |
| Notes (Markdown) and documents (uploads) | `notes/*.md`, `docs/*` | none |
| Tasks / issues dashboard | per-project Beads (Dolt) repo plus `.charter-issues.json` snapshot | `bd` CLI |
| "Ask Bob" conversations | `conversations/<uuid>.json` | `bob acp` (JSON-RPC over stdio) |

Footprint: `app.py` (541 lines), `bob_client.py` (70 lines), 13 templates, 1 JS file, 2 script-style tests.

### Current structure

```
charter-revamp/
├── app.py            ← routing + validation + persistence + locking + Beads adapter
│                       + background scheduler + CLI command + Jinja filters + error handler
├── bob_client.py     ← ACP/JSON-RPC client (the only real module boundary)
├── templates/        ← dense, mostly single-line Jinja; macros live in base.html
├── static/           ← CSS, one polling script, icons
├── seed/links.json   ← project link template
└── tests/            ← smoke.py, bob_chats.py (top-level scripts, no runner)
```

### Current data flow (as implemented)

```
Browser ──HTTP──▶ Flask view function (app.py)
                    │  validates form (field/http_url/abort)
                    │  takes flock (.lock / .issue-sync.lock / .<cid>.lock)
                    │  read_json → mutate dict → atomic_write(json.dumps)
                    ├──▶ subprocess `bd …`  (abort(503) on failure, inside the helper)
                    ├──▶ asyncio.run(ask_bob(...))  (blocks a gunicorn thread ≤ 90 s)
                    └──▶ render_template(...)  (templates re-read JSON via summary())

Background thread "charter-issue-sync" (lazy-started from a GET)
   └─▶ ThreadPoolExecutor(3) ─▶ sync_tracker ─▶ bd(...) ─▶ .charter-issues.json
```

---

## 2. Findings by abstraction level

### 2.1 Module / layering: one file plays every role

`app.py` mixes at least eight responsibilities with no internal seam:

| Responsibility | Where | Smell |
|---|---|---|
| App/config/bootstrap | L24-29 | Side effects at import (`ROOT.mkdir`). Tests must set `CHARTER_DATA` *before* importing the module |
| Persistence primitives | L36-51 | Fine individually, but called directly from 15+ views |
| Domain rules (slug, tag normalisation, link uniqueness) | L53-57, L186-264, L294-296 | Interleaved with `request.form` and `abort` |
| Beads adapter | L60-67, L94-145 | The adapter calls `abort(503)`, so HTTP concerns leak into infrastructure |
| Background scheduler | L70-129 | Module-level mutable globals, started lazily from `GET` handlers |
| Admin CLI | L153-172 | Lives beside routes, shares helpers |
| Presentation (filters, error handler) | L476-494 | Registered mid-file, scattered |
| Routes (~20) | whole file | Order of definition is incidental |

**Consequence:** every change touches the one file, nothing can be unit-tested without Flask's request context, and the Beads and Bob integrations cannot be swapped or faked without `unittest.mock.patch('app.bd')` (which `tests/smoke.py` does).

### 2.2 Persistence: a hand-rolled document store with no abstraction

The repeated idiom is:

```python
with lock(path):                      # add_link, tags, selected_tags, project_tags, note, upload
    data = read_json(target)
    data[key] = value                 # domain mutation
    atomic_write(target, json.dumps(data, indent=2) + '\n')
```

- It appears in 5 places, with the serialisation format (`indent=2` + trailing newline) copy-pasted each time. `new()` and `save_snapshot()` use different formats (no `indent`, no newline).
- The "schema" is implicit: `summary()` (L182) returns `dict(id=..., **project.json, links=...)`. Missing keys such as `tags` are handled with `.get` in templates but not in Python.
- Notes use a bespoke file format (`<!-- {json} -->\n\n body`, L323-325, L430) with its own parser and an escape hack (`replace('-->', r'-->')`). A corrupt note raises `ValueError` and takes down the whole project page.
- Locking is coarse and inconsistent:
  - `.lock` is one per project, shared by links, tags, notes and uploads.
  - `ROOT/.lock` serialises all tag writes.
  - `.issue-sync.lock` guards the tracker.
  - `conversation()` hand-rolls non-blocking `flock` instead of using `lock()`.
  - `fcntl.flock` is POSIX-only and the README itself documents data loss over Colima SSHFS.
- Read amplification: `index()` calls `summary()` for every project (2 file reads each). `conversations()` parses every chat JSON on every request just to show titles.

### 2.3 Request handling: fat controllers and handler-to-handler calls

- `conversation()` (L373-406) is a 33-line view that does ID validation, symlink defence, locking, optimistic concurrency, persistence, calling an external agent, error recording and a second persistence step. This is the application's most important workflow and has no service seam.
- `dashboard_bob()` (L409-412) **calls another view function directly** (`return conversation(pid, ...)`) instead of sharing a service. This ties two URLs together by accident.
- `project()` (L328-344) is a three-way `if tab ==` dispatcher that also starts the background worker. A GET with a side effect is hidden coupling.
- `issues()` (L514-541) builds a view-model (filtering, sorting, status set union) inline. It is the only place that logic exists, so it cannot be reused or tested alone.
- Validation is procedural (`field()`, `http_url()`, regexes repeated at L177, L361, L376, L420, L468). The ID patterns `[a-f0-9]{32}` and `[0-9a-f]{32}` are spelled differently in different spots.

### 2.4 Integrations

**Beads (`bd`)**
- Good: the snapshot (`.charter-issues.json`) is a sound read-through cache. GETs never shell out (tests assert this), and `attempted >= requested` is a neat staleness guard.
- Weak: `bd()` mixes subprocess execution, env construction and `abort(503)`. `sync_tracker` then has to catch `HTTPException` to survive its own helper (L101). That is a layering inversion.
- Weak: `change_issue` merges CLI results into the snapshot by hand and falls back to a full sync if never synced. That is cache-invalidation logic embedded in a route helper.
- Weak: scheduler lifecycle is module-global state (`_scheduler`, `_issue_readers`, `_scheduler_lock`). It is only correct with `--workers 1` (the Dockerfile pins this, the README's native command does not). With N workers you get N schedulers hitting the same Dolt stores. There is no shutdown or health reporting.
- Weak: `POST /issues/sync` blocks the request thread on `future.result()` for every project, with up to 90 s per `bd` call.

**Bob (`bob_client.py`)**
- Good: it is a real module boundary with a narrow function signature, typed error (`BobError`), a hard timeout and guaranteed subprocess cleanup in `finally`. Tests use a fake `bob` executable on `PATH`, which is a good seam.
- Weak: `ask_bob` is one 60-line function with two nested closures (`send`, `call`) and a `run` coroutine. JSON-RPC framing, ACP protocol steps, prompt construction and result validation are all in the same scope. Request IDs `1, 2, 3` are hard-coded, and `timeout=90`, the `4 MiB` limit and `'bob/mode': 'ask'` are inline magic values.
- Weak: history is re-serialised into the prompt as JSON on every turn (growth is O(n) per turn, with no truncation or token budget). Errored turns are included with `reply: null`.
- Weak: `asyncio.run()` inside a sync Flask view holds one of 4 gunicorn threads, and the per-conversation `flock`, for up to 90 s. Four concurrent questions starve the whole app.
- Weak: no `Protocol`/interface, so the view imports the concrete function.

### 2.5 Presentation

- Templates are dense one-liners with inline `style=` and logic (`issues.html` L24-37). `base.html` holds three macros that belong in a macros file. There is only one real partial (`_tag_fields.html`).
- Server-side rendering plus a 30-second full-page refetch/DOM-swap (`issue-refresh.js`) is simple and robust, but it re-runs the whole `issues()` view and re-parses the HTML. Acceptable at this scale; it does not scale to many projects.
- Security posture is reasonable for local single-user use: path/symlink checks, `secure_filename`, Markdown with `html: False`, `rel=noopener`. Gaps worth recording: CSRF is an Origin check only when the header is present (L476-479), so a request with no `Origin` passes; `SECRET_KEY` and sessions are unused.

### 2.6 Tests, tooling, delivery

- `tests/smoke.py` is a 100-line top-level script. It gives broad end-to-end coverage against real Beads, which is valuable, but it is one failure domain (first failed assert hides the rest), has no fixtures, and is only documented to run inside Docker.
- No `pytest`, no linter configuration (`ruff`), no `pyproject.toml`, no type hints anywhere. This conflicts with the project owner's stated convention of running linting before commit.
- `requirements.txt` pins `Flask==3.1.3`, `markdown-it-py==4.0.0`, `gunicorn==25.1.0`. I could not verify these exist on PyPI from this environment (`pip index` returned nothing), so check them before the next dependency bump.
- Dockerfile is good: checksum-verified `bd`, non-root user, loopback-only publish in compose. It has no `HEALTHCHECK`, and the image deliberately has no Bob.

---

## 3. Pros and cons of the current implementation

| Area | Pros | Cons |
|---|---|---|
| **Overall structure** | Tiny, readable end to end; no framework magic; easy to deploy (3 pinned deps) | Single 541-line module; no layering; no package; import-time side effects |
| **Storage** | Human-readable files, trivially backed up; atomic writes via `os.replace`; per-project isolation | No repository/schema layer; JSON read-modify-write idiom copy-pasted; inconsistent serialisation; custom note format; O(n) scans on list pages |
| **Concurrency** | Atomic replace plus flock avoids torn writes; optimistic `version` checks on notes and chats are a good touch | Coarse shared locks; hand-rolled flock in `conversation()`; flock is unreliable on SSHFS/NFS (README admits it); lock files accumulate |
| **Domain model** | Simple, obvious entities | Entities are bare dicts; rules live in views and helpers; `summary()` assembles ad-hoc shape |
| **Validation** | Strict allow-list style (regex IDs, `http_url`, symlink checks) | Duplicated, inconsistently-spelled regexes; validation coupled to `request.form`/`abort`, so not reusable |
| **Beads integration** | Snapshot cache keeps GETs fast and failure-tolerant; staleness guard; verified by tests | Adapter calls `abort`; catches `HTTPException` to survive itself; scheduler is module-global and worker-count-sensitive; sync blocks request threads |
| **Bob integration** | Clean module boundary; typed error; timeout and cleanup; fake-binary test seam | One long function with closures; magic constants; full history re-sent each turn; blocks a worker thread up to 90 s; no interface |
| **Routing** | Short, idiomatic Flask routes; `url_for` used consistently | Handler calls handler (`dashboard_bob`); GET with side effect (`start_sync_worker`); generic endpoint names (`new`, `task`, `note`) |
| **Templates/UI** | No JS framework; accessible attributes (`aria-current`, `role=alert`); polling preserves form drafts | Dense one-liners; inline styles; macros inside `base.html`; view-model logic partly in templates |
| **Security** | Path and symlink hardening; `secure_filename`; Markdown HTML disabled; loopback bind; hash-pinned `bd` | Origin check skipped when header absent; no CSRF token; error text from `bd` logged but parsing of `bd` output trusted |
| **Testing** | Real Beads in tests (high fidelity); fake `bob` binary; asserts "GET never calls bd" | Script not a test suite; no fixtures or isolation between assertions; no unit tests (nothing is unit-testable); no CI config; Docker-only instructions |
| **Tooling/quality** | Dependencies minimal and pinned | No linter, type hints, `pyproject.toml`; versions unverified here |
| **Ops** | Hardened container, healthy compose defaults | `--workers 1` is a hidden correctness requirement (scheduler); no healthcheck; no structured logging |

**Net assessment:** this is an effective, deliberately small application whose *behaviour* is well considered (atomic writes, optimistic concurrency, snapshot cache, safe-by-default parsing). The weakness is *structural*. Everything depends directly on Flask's request context and on the filesystem layout, so each new feature (a new entity, a new integration, a second worker) increases coupling. The right next step is to extract seams, not to rewrite.

---

## 4. Proposed architecture

Goal: keep the file-backed, no-database simplicity, but introduce four seams: **config/app factory**, **storage**, **services (domain logic)** and **ports/adapters** for Beads and Bob. Views become thin.

### 4.1 Target layout

```
charter/
├── __init__.py            # create_app(settings)
├── config.py              # Settings dataclass (env → typed)
├── errors.py              # DomainError hierarchy (no Flask imports)
├── domain/
│   ├── models.py          # Project, Note, Conversation, Turn, Issue (dataclasses)
│   └── ids.py             # slugify(), ID patterns, Flask URL converters
├── storage/
│   ├── fs.py              # JsonDoc, FileLock, safe_path()
│   └── repos.py           # ProjectRepo, NoteRepo, TagRepo, ChatRepo
├── services/
│   ├── projects.py        # onboarding, links
│   ├── tags.py
│   ├── notes.py
│   ├── chats.py           # ChatService (turn workflow)
│   └── issues.py          # IssueService + SnapshotCache
├── adapters/
│   ├── beads.py           # BeadsCLI implements IssueTracker
│   └── bob.py             # AcpBob implements Assistant
├── jobs/
│   └── issue_sync.py      # IssueSyncer with start()/stop()
├── web/
│   ├── __init__.py        # register_blueprints, error handlers, filters
│   ├── projects.py  notes.py  docs.py  tags.py  issues.py  chats.py
│   └── templates/ (macros.html, partials/…)
└── cli.py                 # configure-trackers etc.
tests/
├── unit/        # services with in-memory fakes
├── integration/ # real bd, fake bob binary
└── conftest.py
```

### 4.2 Application factory and typed settings (removes import-time side effects)

```python
# charter/config.py
from dataclasses import dataclass
from pathlib import Path
import os

@dataclass(frozen=True)
class Settings:
    data_dir: Path
    sync_interval: int = 300
    bob_timeout: int = 90
    max_upload: int = 25 * 1024 * 1024

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(data_dir=Path(os.getenv("CHARTER_DATA", "data")).resolve())
```

```python
# charter/__init__.py
def create_app(settings: Settings | None = None, *, tracker=None, assistant=None) -> Flask:
    settings = settings or Settings.from_env()
    settings.data_dir.mkdir(parents=True, exist_ok=True)

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = settings.max_upload

    fs = FileStore(settings.data_dir)
    app.extensions["charter"] = Container(
        projects=ProjectService(ProjectRepo(fs), tracker or BeadsCLI()),
        chats=ChatService(ChatRepo(fs), assistant or AcpBob(timeout=settings.bob_timeout)),
        issues=IssueService(SnapshotCache(fs), tracker or BeadsCLI()),
        # ...
    )
    register_web(app)
    return app
```

Benefit: tests call `create_app(Settings(tmp_path), tracker=FakeTracker(), assistant=FakeBob())`. No `patch('app.bd')`, no env-before-import ordering.

### 4.3 A storage seam instead of copy-pasted read/lock/write

```python
# charter/storage/fs.py
class JsonDoc:
    """One JSON file with locked, atomic read-modify-write."""
    def __init__(self, path: Path, default=None):
        self.path, self.default = path, default

    def read(self):
        try:
            return json.loads(self.path.read_text())
        except FileNotFoundError:
            return copy.deepcopy(self.default)

    @contextmanager
    def edit(self):
        with FileLock(self.path.with_suffix(".lock")):
            data = self.read()
            yield data                       # caller mutates in place
            self._write(data)

    def _write(self, data):
        atomic_write(self.path, json.dumps(data, indent=2) + "\n")
```

The five duplicated blocks become:

```python
# services/tags.py
def add(self, name: str, url: str | None) -> None:
    name = normalise_tag(name)                       # raises ValidationError
    with self.repo.directory.edit() as tags:
        if name in tags:
            raise Conflict("This tag already exists.")
        tags[name] = validate_http_url(url) if url else docs_search(name)
```

`FileLock` can wrap `fcntl.flock` today and be replaced (for example with `portalocker`, or a lock-directory strategy) for SSHFS later, in one place.

### 4.4 Domain errors instead of `abort()` everywhere

```python
# charter/errors.py  (no Flask import)
class DomainError(Exception):
    status = 400
class ValidationError(DomainError): status = 400
class Conflict(DomainError):        status = 409
class NotFound(DomainError):        status = 404
class TrackerUnavailable(DomainError): status = 503
```

```python
# charter/web/__init__.py
@app.errorhandler(DomainError)
def domain_error(exc):
    return render_template("error.html", message=str(exc)), exc.status
```

This removes the `except HTTPException` workaround in `sync_tracker` and lets services and background jobs raise the same errors without a request context.

### 4.5 Ports and adapters for Beads and Bob

```python
# charter/services/ports.py
from typing import Protocol

class IssueTracker(Protocol):
    def list_all(self, project_dir: Path) -> list[Issue]: ...
    def create(self, project_dir: Path, title: str, priority: int) -> Issue: ...
    def close(self, project_dir: Path, issue_id: str) -> Issue: ...

class Assistant(Protocol):
    def reply(self, workspace: Path, turns: Sequence[Turn]) -> str: ...   # raises AssistantError
```

```python
# charter/adapters/beads.py
class BeadsCLI:
    def __init__(self, binary="bd", timeout=90):
        self.binary, self.timeout = binary, timeout

    def _run(self, project_dir: Path, *args) -> str:
        proc = subprocess.run(
            [self.binary, *args], cwd=project_dir / "tasks", capture_output=True,
            text=True, timeout=self.timeout, env=self._env(project_dir))
        if proc.returncode:
            raise TrackerUnavailable(proc.stderr.strip()[:500])
        return proc.stdout
```

The Bob adapter can split framing from protocol so each piece is testable:

```python
# charter/adapters/bob.py
class JsonRpcPipe:
    """Newline-delimited JSON-RPC over a subprocess. Knows nothing about ACP."""
    async def request(self, method, params) -> dict: ...
    async def notifications(self): ...           # async iterator of session/update

class AcpBob:
    PROTOCOL = 1
    MODE = "ask"

    def reply(self, workspace, turns):
        return asyncio.run(asyncio.wait_for(self._reply(workspace, turns), self.timeout))

    async def _reply(self, workspace, turns):
        async with self._spawn(workspace) as rpc:
            await rpc.request("initialize", {"protocolVersion": self.PROTOCOL, "clientCapabilities": {}})
            session = await rpc.request("session/new", self._session_params(workspace))
            text = await self._prompt(rpc, session["sessionId"], build_prompt(turns))
        return text

def build_prompt(turns, *, max_chars=24_000) -> str:   # pure function → trivially unit-tested
    ...
```

Request IDs move into `JsonRpcPipe` (an incrementing counter), the timeout and constants become named, and `build_prompt` gains a place to implement a history budget.

### 4.6 Service layer for the one complex workflow

```python
# charter/services/chats.py
class ChatService:
    def __init__(self, repo: ChatRepo, assistant: Assistant): ...

    def ask(self, project: Project, cid: str, question: str, expected_version: int) -> Conversation:
        with self.repo.exclusive(project, cid, blocking=False) as chat:   # raises Conflict if busy
            if len(chat.turns) != expected_version:
                raise Conflict("This conversation has changed. Reopen it.")
            turn = chat.append_question(question)
            self.repo.save(chat)                                          # question is durable first
            try:
                turn.reply = self.assistant.reply(project.path, chat.turns)
            except AssistantError as exc:
                turn.error = str(exc)
            turn.finish()
            self.repo.save(chat)
        return chat
```

The view collapses to three lines, and both `/conversations/<cid>` and the dashboard form call `chats.ask(...)`, which removes the handler-calls-handler pattern:

```python
# charter/web/chats.py
@bp.post("/p/<slug:pid>/conversations/<hex32:cid>")
def send(pid, cid):
    svc.chats.ask(svc.projects.get(pid), cid, form_text("question", 12000), form_int("version"))
    return redirect(url_for(".show", pid=pid, cid=cid))
```

To stop a slow answer from pinning a gunicorn thread, the same `ask()` can later run on a small executor, with the page polling like the issues refresh does. The service boundary makes that a local change.

### 4.7 Issue sync as an owned component, not module globals

```python
# charter/jobs/issue_sync.py
class IssueSyncer:
    def __init__(self, issues: IssueService, projects: ProjectService, interval: int):
        self._stop = threading.Event()
        self._thread = None

    def start(self):                       # called from create_app / gunicorn post_fork
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="issue-sync", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.wait(self.interval):      # interruptible, no sleep()
            self.issues.refresh_stale(self.projects.all(), max_age=self.interval)
```

- Start it at app start-up (or `post_fork`), not from a `GET`.
- Guard cross-process duplication with the existing `.issue-sync.lock` (non-blocking) so `--workers N` stays safe.
- `SnapshotCache` owns the snapshot schema (`items`, `synced`, `attempted`, `failed`) as a dataclass instead of a bare dict.

### 4.8 Typed models and URL converters (kills the regex drift)

```python
# charter/domain/models.py
@dataclass
class Note:
    id: str
    title: str
    body: str
    created: str
    updated: str

# charter/domain/ids.py
class Hex32(BaseConverter):
    regex = r"[0-9a-f]{32}"
class Slug(BaseConverter):
    regex = r"[a-z0-9][a-z0-9-]*"
app.url_map.converters.update(hex32=Hex32, slug=Slug)
```

Routes then declare `<slug:pid>` and `<hex32:cid>`, and Flask returns 404 before the view runs. This replaces the five scattered regex checks.

### 4.9 Blueprints and templates

- One blueprint per capability (`projects`, `notes`, `docs`, `tags`, `issues`, `chats`), each about 40-80 lines.
- Move macros from `base.html` to `macros.html`. Split `issues.html` into `_issue_table.html` and `_composer.html`. Move inline `style=` into `style.css`.
- Make `issues.html`'s `#issue-results` a partial that the same endpoint can return alone (`?partial=1`), so the polling script stops re-downloading the full page.

### 4.10 Tests

```python
# tests/conftest.py
@pytest.fixture
def app(tmp_path):
    return create_app(Settings(tmp_path), tracker=FakeTracker(), assistant=FakeBob())

# tests/unit/test_tags.py
def test_duplicate_tag_conflicts(app):
    svc = app.extensions["charter"].tags
    svc.add("PowerVS", None)
    with pytest.raises(Conflict):
        svc.add("powervs", None)
```

- Keep the current real-Beads script as `tests/integration/` (marked `@pytest.mark.integration`), and split it into one test per behaviour.
- Add `pyproject.toml` with `ruff`, `pytest` and optionally `mypy --strict` on `services/` and `adapters/`.

---

## 5. Suggested migration order (incremental, each step shippable)

| # | Step | Risk | Payoff |
|---|---|---|---|
| 1 | Add `pyproject.toml`, `ruff`, `pytest`; convert `smoke.py` into pytest tests unchanged | Low | Fast feedback, lint gate |
| 2 | Introduce `create_app()` + `Settings`; keep all routes in place | Low | Removes import-time side effects, enables fakes |
| 3 | Extract `errors.py` and replace `abort()` in helpers with domain errors | Low | Fixes `bd()`/`sync_tracker` layering |
| 4 | Extract `JsonDoc`/`FileLock` and collapse the five read-lock-write blocks | Low | Largest duplication win; single place to fix SSHFS locking |
| 5 | Add URL converters for `slug`/`hex32` | Low | Removes regex drift |
| 6 | Move Beads code to `adapters/beads.py` and `IssueSyncer`; start from app start, not `GET` | Medium | Removes globals, makes `--workers N` safe |
| 7 | Extract `ChatService`, split `bob_client` into `JsonRpcPipe` + `AcpBob`, add `build_prompt` budget | Medium | Testable workflow; removes handler-calls-handler |
| 8 | Split into blueprints and template partials | Low | Readability, smaller diffs |
| 9 | Decide on async chat replies (thread pool + polling) | Medium | Stops 90 s thread pinning |

## 6. Things deliberately **not** recommended

- **A database or ORM.** The folder-per-project layout is a feature: it keeps backups, inspection and Beads' own per-project Dolt repos simple. A `repos.py` layer is enough abstraction.
- **A JS framework or WebSockets.** Server-rendered pages plus partial polling fit a single-user local tool.
- **A DI framework.** A plain container built in `create_app()` is sufficient at this size.
- **A big-bang rewrite.** Steps 1-5 give most of the benefit at low risk and keep the existing end-to-end test as a safety net.

## 7. Open questions worth confirming

1. Is multi-worker gunicorn, or any non-local filesystem such as SSHFS or NFS, a real target? That decides how much to invest in the lock abstraction (step 4) and sync de-duplication (step 6).
2. Should Bob replies stay synchronous? A 90 s blocking request is fine for one user but sets a hard concurrency ceiling of 4.
3. Is the Origin-only CSRF posture acceptable if the bind address ever moves off loopback (Dockerfile binds `0.0.0.0`, compose publishes loopback only)?
