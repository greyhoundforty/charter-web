# Hosted Mode (App ID Sign-in, Private Workspaces) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let several signed-in people use one Charter, each in a private workspace, with sign-in through IBM Cloud App ID and an e-mail allow-list.

**Architecture:** Authlib runs the OpenID Connect flow inside Charter. A `before_request` guard requires a session; the signed-in person's id selects a folder `data/users/<id>/` through the existing `root()` seam; documents live in each project's `docs/` folder, so they follow. A new `CHARTER_REQUIRE_AUTH` switch makes missing configuration fail closed. Without it Charter behaves as today.

**Tech Stack:** Python 3.12+, Flask, Authlib, requests, Werkzeug `ProxyFix`, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-14-hosted-mode-design.md`

## Global Constraints

- Hosted mode is on only when `CHARTER_REQUIRE_AUTH=1` (also `true` or `yes`, case-insensitive). Then all of these are required, and startup fails naming any that are missing: `CHARTER_OIDC_DISCOVERY_URL`, `CHARTER_OIDC_CLIENT_ID`, `CHARTER_OIDC_CLIENT_SECRET`, `CHARTER_SECRET_KEY`, `CHARTER_ALLOWED_EMAILS` (comma separated, case-insensitive).
- Any `CHARTER_OIDC_*` variable set without `CHARTER_REQUIRE_AUTH` is a startup error. Hosted mode with `CHARTER_MEETINGS_DIR` set is a startup error.
- Routes: `GET /login`, `GET /auth/callback`, `POST /logout`, `GET /signed-out`, `GET /healthz`. Exempt from the sign-in guard: those, plus static files. Everything else needs a session.
- The session cookie is signed, `Secure`, `HttpOnly`, `SameSite=Lax`, and lasts 12 hours.
- The workspace id is the first 32 hex characters of the SHA-256 of the App ID `sub`. Workspace folders are `data/users/<id>/`.
- `ProxyFix` (`x_for=1, x_proto=1, x_host=1`) is applied in hosted mode only. Charter's host and origin checks still apply; the public host name goes in `CHARTER_ALLOWED_HOSTS`.
- `auth.py` and `workspaces.py` import no Flask. New root modules go in the `Dockerfile` COPY list and `.dockerignore` (guarded by `tests/test_packaging.py`).
- Pin versions verified on PyPI: `Authlib==1.9.11`, `requests==2.34.2`.
- Hosted mode is off by default, so every existing test must pass unchanged.
- Everything that reads or writes a person's data goes through `web.common.root()`: projects, tags, notes, documents, tasks, the sidebar quick links (`quick-links.json`) and the import staging folder (`.imports/`). Hosted mode changes only `root()`, so these become per person without further change. Pages shown while nobody is signed in (sign-in, 401, 403, signed-out) must show nothing from any workspace.
- Run `ruff check .` and `.venv/bin/python -m pytest -q` before every commit (the shell's default `python` is a different interpreter from the project's `.venv`). Commit trailer: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

## Review Focus

- A `next` value that points off the site (`//evil.example`, `https://evil.example`, `/\evil`, a newline) must never be followed after sign-in. Pinned in Task 3.
- An ID token with `email_verified` false, a missing `email` or `sub`, or an address that differs from the list only in case. Pinned in Task 3.
- An address removed from the allow-list loses access on its next request, not after the 12-hour session ends. Pinned in Task 4.
- Hosted mode with a missing, partial or conflicting configuration refuses to start. Pinned in Task 1.
- Reaching another person's data by any route: every route with a project id, plus tags, tasks and documents. A generic test walks the URL map. Pinned in Task 6.
- A signed-out visitor, or a person refused at the access-list page, seeing anything from a workspace: the sidebar quick links, project names, a staged import. Pinned in Task 4.
- One person opening another's staged import token, or their import landing in the wrong workspace. Pinned in Task 6.

---

### Task 1: Hosted-mode settings

**Files:**
- Create: `auth.py`
- Modify: `app.py` (`Settings`, `Settings.from_env`), `Dockerfile` (COPY list), `.dockerignore`
- Test: `tests/test_hosted_settings.py`

**Interfaces:**
- Produces: `errors.ConfigError(Exception)`: a startup configuration problem, not a web error.
- Produces: `auth.HostedSettings` (frozen dataclass: `discovery_url: str, client_id: str, client_secret: str, secret_key: str, allowed_emails: frozenset[str]`).
- Produces: `auth.hosted_settings_from_env(env: Mapping[str, str], *, meetings_dir) -> HostedSettings | None`, following the rules in Global Constraints. The message names every missing variable. E-mails are stripped and lower-cased; empty entries dropped; an empty list counts as missing.
- Produces: `Settings.hosted: HostedSettings | None = None`, filled by `Settings.from_env()` after `meetings_dir`.

- [ ] **Step 1: Write the failing tests**: `test_off_by_default`, `test_all_settings_turn_it_on` (including `true` and `YES`), `test_missing_settings_are_named`, `test_oidc_settings_without_the_switch_are_an_error`, `test_meetings_and_hosted_mode_conflict`, `test_allowed_emails_are_normalised`, `test_blank_allow_list_counts_as_missing`, `test_settings_from_env_wires_it`.
- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_hosted_settings.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the dataclass, the function and the `Settings` field. Add `auth.py` to the `Dockerfile` COPY list and `.dockerignore` now, because `tests/test_packaging.py` fails for any top-level module that is not in both.
- [ ] **Step 4: Run** `.venv/bin/python -m pytest tests/test_hosted_settings.py tests/test_packaging.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: read the hosted-mode settings`.

### Task 2: Workspaces

**Files:**
- Create: `workspaces.py`
- Modify: `Dockerfile`, `.dockerignore`
- Test: `tests/test_workspaces.py`

**Interfaces:**
- Produces: `workspaces.user_id(sub: str) -> str` (32 lowercase hex characters, stable, different per `sub`).
- Produces: `workspaces.workspace_dir(data_dir: Path, uid: str) -> Path` = `data_dir / 'users' / uid`; raises `ValueError` unless `uid` is exactly 32 lowercase hex characters.
- Produces: `workspaces.ensure_workspace(data_dir: Path, uid: str, email: str, name: str) -> Path`: creates the folder (mode 700) and writes or refreshes `profile.json` (`email`, `name`, `first_seen` kept from the first write, `last_seen` now) through `storage.JsonDoc`.
- Produces: `workspaces.workspace_roots(data_dir: Path, hosted: bool) -> list[Path]`: `[data_dir]` when not hosted; when hosted, the sorted real directories under `data_dir/users/` whose names are valid ids (symlinks and other names ignored).

- [ ] **Step 1: Write the failing tests**: `test_user_id_is_stable_hex_and_distinct`, `test_workspace_dir_refuses_bad_ids` (`..`, `a/b`, uppercase, short, empty), `test_ensure_workspace_creates_private_folder_and_profile`, `test_profile_keeps_first_seen_and_updates_last_seen`, `test_roots_when_not_hosted`, `test_roots_when_hosted_ignore_junk_and_symlinks`.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement** the four functions.
- [ ] **Step 4: Run** the tests, then `.venv/bin/python -m pytest tests/test_packaging.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: per-person workspaces`.

### Task 3: Reading the sign-in result

**Files:**
- Modify: `auth.py`
- Test: `tests/test_auth_core.py`

**Interfaces:**
- Produces: `auth.Identity` (frozen dataclass: `uid: str, email: str, name: str`).
- Produces: `auth.identity_from_claims(claims: Mapping, allowed: frozenset[str]) -> Identity`. Requires a non-empty string `sub` and `email`; the lower-cased e-mail must be in `allowed`; an `email_verified` claim that is `False` or the text `false` refuses. Every refusal raises `errors.Forbidden('Your account is not on the access list for this Charter.')`, with the same text whatever the reason. `name` falls back to the e-mail.
- Produces: `auth.safe_next(value: str | None) -> str`: returns `value` only if it is a local path (starts with a single `/`, no scheme or host, no backslash, no control characters or newlines); otherwise `'/'`.
- Produces: `auth.OIDCClient` protocol: `start(redirect_uri: str)` returns a Flask response redirecting to the provider (with state, nonce and PKCE handled inside); `finish() -> Mapping` returns the verified user claims.

- [ ] **Step 1: Write the failing tests**: `test_identity_from_valid_claims`, `test_email_match_ignores_case`, `test_refusals_share_one_message` (not on the list, missing email, missing sub, `email_verified` false and `"false"`), `test_verified_true_or_absent_is_fine`, `test_name_falls_back_to_email`, and `test_safe_next` parametrized over `/`, `/p/x?tab=notes` (kept) and `//evil.example`, `https://evil.example`, `/\evil`, `/a\nb`, `javascript:x`, `''`, `None` (all become `/`).
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement** the three items. `identity_from_claims` uses `workspaces.user_id(sub)` for `uid`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat: check who signed in`.

### Task 4: The sign-in flow, guard and workspace seam

**Files:**
- Create: `web/auth.py`
- Modify: `auth.py` (Authlib client), `app.py`, `web/__init__.py`, `web/common.py`, `templates/base.html`, `requirements.txt`
- Test: `tests/test_hosted_web.py`; modify `tests/fakes.py`

**Interfaces:**
- Consumes: `HostedSettings`, `identity_from_claims`, `safe_next`, `ensure_workspace`, `workspace_dir`, `OIDCClient`.
- Produces: `auth.AuthlibOIDC(app, settings: HostedSettings)` implementing `OIDCClient` with Authlib's Flask client (`server_metadata_url` from the discovery URL, scope `openid email profile`, PKCE `S256`).
- Produces: `create_app(settings=None, tracker=None, oidc=None)`; in hosted mode `oidc` defaults to `AuthlibOIDC`. The hosted app sets `secret_key`, the cookie flags and a 12-hour lifetime, applies `ProxyFix`, registers the `auth` blueprint and a `before_request` guard placed after the host and origin checks.
- Produces: `tests.fakes.FakeOIDC(claims)`: `start` redirects to `/auth/callback?code=ok`; `finish` returns the `claims` attribute (tests change it between sign-ins).
- Produces: in hosted mode `web.common.root()` is `workspace_dir(data_dir, g.uid)` for the signed-in person; in a hosted request with nobody signed in (the exempt pages) it raises `RuntimeError`, never falling back to `data_dir`; outside a hosted app it behaves as before. `web.common.quick_links()` already catches any error and shows no links, so the sign-in pages simply have none. The guard sets `g.uid` from the session after re-checking that the session's e-mail is still in the allow-list.

Behaviour:
- Signed-out `GET`/`HEAD` redirects to `/login?next=<safe_next(path+query)>`; any other method gets a 401 page. `/login` stores `safe_next` in the session and returns `oidc.start(url_for('auth.callback', _external=True))`.
- `/auth/callback` calls `oidc.finish()`, then `identity_from_claims`; on `Forbidden` it renders the 403 page and creates no session. On success it clears the session, sets `uid`, `email`, `name`, makes it permanent, calls `ensure_workspace`, and redirects to the remembered `next` (re-checked with `safe_next`).
- `POST /logout` clears the session and redirects to `/signed-out`, a public page with a **Sign in** link. `GET /healthz` returns `ok` as plain text, never touching a session.
- `templates/base.html` shows the signed-in e-mail and a **Sign out** button (a POST form) only when a session exists.

- [ ] **Step 1: Add dependencies** `Authlib==1.9.11` and `requests==2.34.2` to `requirements.txt` and install them.
- [ ] **Step 2: Write the failing tests** in `tests/test_hosted_web.py` (hosted app with `FakeTracker`, `FakeOIDC`, and a client using `base_url='https://charter.example.org'`): `test_signed_out_page_redirects_to_login_with_next`, `test_signed_out_post_gets_401`, `test_healthz_and_static_need_no_sign_in`, `test_login_then_callback_creates_session_and_lands_on_next`, `test_callback_refuses_people_not_on_the_list_and_sets_no_session`, `test_off_site_next_is_ignored` (`/login?next=//evil.example` ends at `/`), `test_session_cookie_flags` (`Secure`, `HttpOnly`, `SameSite=Lax`, an expiry about 12 hours out), `test_removing_an_address_from_the_list_ends_access_on_the_next_request` (change the allowed set in the app's settings and request again), `test_logout_clears_the_session_and_lands_on_signed_out`, `test_banner_shows_email_and_sign_out_only_when_signed_in`, `test_forwarded_headers_build_the_callback_address` (`X-Forwarded-Proto: https`, `X-Forwarded-Host: charter.example.org`; the redirect from `FakeOIDC.start` was given an `https://charter.example.org/auth/callback` address), `test_first_sign_in_creates_the_workspace_and_projects_land_in_it` (create a project; it exists under `data/users/<uid>/`, not under `data/`), `test_uploaded_documents_land_in_the_workspace` (an upload is a file under `data/users/<uid>/<project>/docs/`), `test_signed_out_pages_show_nothing_from_any_workspace` (with a project, a tag and a `quick-links.json` in a person's workspace and another `quick-links.json` in `data/`: the 401 page, the sign-in redirect, the 403 page and `/signed-out` contain none of their names or links and still render), `test_the_data_folders_own_quick_links_are_never_used_in_hosted_mode`, `test_single_user_mode_is_untouched` (no hosted settings: pages open without sign-in and `root()` is the data folder), `test_real_authlib_client_registers_from_the_discovery_url` (with the discovery document served by a stub through the `requests` adapter or by monkeypatching Authlib's metadata fetch; asserts the registered authorization endpoint).
- [ ] **Step 3: Run** them. Expected: FAIL.
- [ ] **Step 4: Implement** per the interfaces. The guard exempts endpoints `static`, `auth.login`, `auth.callback`, `auth.signed_out` and `auth.healthz`. If Authlib's token response lacks `email` in `userinfo`, fall back to the provider's userinfo endpoint inside `AuthlibOIDC.finish()`.
- [ ] **Step 5: Run** `.venv/bin/python -m pytest -q`. Expected: all pass.
- [ ] **Step 6: Commit** `feat: sign in with OpenID Connect and work in a private workspace`.

### Task 5: Background work across every workspace

**Files:**
- Modify: `app.py`, `web/common.py`
- Test: `tests/test_hosted_background.py`

**Interfaces:**
- Consumes: `workspace_roots`.
- Produces: `web.common.all_project_paths(data_dir: Path, hosted: bool) -> list[Path]`: every project folder in every workspace root. `create_app` uses it for the issue syncer's project provider, and runs `sweep_deleted`, `sweep_onboarding` (leftover `.onboard-*` folders from a crash) and `configure_trackers` over every root from `workspace_roots`.

- [ ] **Step 1: Write the failing tests**: `test_syncer_provider_covers_every_workspace` (two workspaces with projects; the provider returns all of them), `test_startup_sweeps_leftover_deletions_and_onboarding_folders_in_every_workspace` (an old `.onboard-x` and a `.deleting-x` in each of two workspaces are removed; a fresh `.onboard-y` stays), `test_configure_trackers_visits_every_workspace`, `test_not_hosted_covers_only_the_data_folder`, `test_one_persons_sync_now_does_not_touch_anothers` (POST `/tasks/sync` as person A calls `tracker.list_all` only for A's projects).
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement** `all_project_paths` and the three call sites.
- [ ] **Step 4: Run** `.venv/bin/python -m pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit** `feat: sync and clean up every workspace`.

### Task 6: Isolation tests and documentation

**Files:**
- Create: `tests/test_hosted_isolation.py`, `docs/hosted.md`
- Modify: `README.md`, `docs/development.md`

- [ ] **Step 1: Write the isolation tests** (plus the import and quick-link tests named after them) with two signed-in people (separate clients, `FakeOIDC` claims differing in `sub` and `email`, both on the allow-list): `test_people_see_only_their_own_projects_tags_and_tasks` (A creates a project, a tag and a task; B's home page, tag directory and task dashboard show none of it), `test_another_persons_project_urls_are_404` (A's note, document download, delete page, links and tags pages as B), `test_posts_to_another_persons_project_change_nothing` (B posts a note, a task, an upload and a delete to A's project id; compare A's files before and after), `test_every_project_route_404s_for_another_persons_project` (iterate `app.url_map.iter_rules()`; for every rule containing `<slug:pid>`, request it as B with A's project id using each allowed method; assert 404 or 405 and no change in A's files; the test fails if a rule has no sample values, so a new route cannot slip through unchecked), `test_documents_are_kept_in_separate_workspaces` (the same file name uploaded by both people stays two separate files; B cannot download A's), `test_two_people_can_use_the_same_project_name`, `test_quick_links_are_per_person` (each sees only their own `quick-links.json`, and a person with none sees no section), `test_imports_are_private_to_the_person` (A uploads an export through `/import` and gets a token; B gets 404 for that token on GET and POST; A's import creates projects only in A's workspace; the staging folder is `data/users/<A>/.imports/`), `test_imports_by_two_people_do_not_mix_names` (both import a project called Acme and neither is renamed to "(imported)").
- [ ] **Step 2: Run** them. Expected: PASS if Tasks 4 and 5 are right; any FAIL is a leak. Fix the route that leaks, with a test pinned first, before continuing.
- [ ] **Step 3: Write `docs/hosted.md`**: what hosted mode is, the settings table (the five variables, the switch, `CHARTER_ALLOWED_HOSTS`), creating the App ID instance, registering the redirect address `https://<host>/auth/callback`, adding Cloud Directory users and keeping self-sign-up off (if the console offers it), the allow-list, what each person's data folder looks like (including their own quick links file and import staging), that a hosted install starts empty and the single-user `data/` projects are not shown (bring them across with **Import** or by copying a project folder into `data/users/<id>/`), that the session cookie is `Secure` so a plain-http address cannot keep a session (use HTTPS), that sign-out does not end the App ID session, and the open checks listed in the spec. Add the settings rows to the README configuration table and a pointer; add the new modules to `docs/development.md`.
- [ ] **Step 4: Run** `ruff check .` and `.venv/bin/python -m pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit** `test: another person's data is unreachable; docs: hosted mode`.

## Self-review

- Spec coverage: settings and fail-closed switch (Task 1), user id and folders (Task 2), allow-list, `email_verified`, safe `next` (Task 3), login, callback, logout, healthz, guard, cookie, `ProxyFix`, banner and workspace seam (Task 4), background work over all workspaces (Task 5), isolation and docs (Task 6).
- Names used across tasks: `HostedSettings`, `hosted_settings_from_env`, `Identity`, `identity_from_claims`, `safe_next`, `OIDCClient`, `AuthlibOIDC`, `FakeOIDC`, `workspace_dir`, `ensure_workspace`, `workspace_roots`, `all_project_paths`.
- Additions to the spec, made for safety: the guard re-checks the allow-list on every request, and `/signed-out` exists so logout does not immediately sign the person back in. Record as rulings when executing.
- Open at deployment (cannot be tested here): that App ID returns `email` for the requested scopes, the exact logout behaviour, and that Cloud Directory sign-up is limited to invited users.
