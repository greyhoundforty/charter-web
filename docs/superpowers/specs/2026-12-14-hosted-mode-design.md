# Hosted mode: sign-in with App ID and a private workspace per person

Status: draft, waiting for approval. Nothing is built yet.

This is the first of two designs for putting Charter on a VM that colleagues can use. The second, deploying the VM (network, Docker Compose, HTTPS), comes after this one is built, because it depends on it. Documents stay as files in each project's folder (an object store was tried and dropped: see the `archive/garage-documents` tag), so a person's documents are private for the same reason their notes are.

## Intent

Let a few colleagues use one shared Charter at a web address. They sign in through IBM Cloud App ID, and each person gets their own private workspace: their own projects, notes, tasks, tags and documents. Nobody sees anyone else's.

## Goals

- Unsigned-in visitors cannot see or change anything.
- Only people on an e-mail allow-list can get in, even if they can sign in to App ID.
- Each signed-in person works in a separate folder that holds their projects, notes, tasks, tags and documents.
- Everything about signing in is configuration, so one image works for local use and for hosting.
- Running Charter for yourself, with no settings, behaves exactly as it does today.

## Non-goals

- Roles, sharing between people, an admin screen, or removing a person's data through the app.
- Signing in with anything but App ID in this phase. The code speaks standard OpenID Connect, so another provider is a settings change.
- Single sign-out from App ID.
- The meetings feature in hosted mode (see Constraints).

## Anti-goals

- One person reading or changing another's data, through any route, URL or filename.
- A hosted deployment that starts without sign-in because a setting was forgotten.
- Secrets in the repository, in logs, or in the image.

## Constraints

- Charter has no concept of a user today. Almost every page finds the data folder through one function, `root()` in `web/common.py`. That is the seam for this design.
- Charter is one process with one gunicorn worker, background threads and file locks, so it stays on one VM and one instance.
- The meetings feature reads one person's OneDrive and is meant for one person, so hosted mode refuses to start if both are configured.
- Findings from the research note (`research/code-engine-appid` branch): App ID exposes a standard OIDC discovery URL, supports the authorization-code flow with `openid`, `state`, `nonce` and PKCE, and its free plan allows 1,000 users. Not yet verified, and checked at deploy time: whether ID tokens carry `email_verified`, whether Cloud Directory sign-up can be turned off, and App ID's logout endpoint.

## Approaches considered

For separating people:

1. **One Charter, one folder per person (chosen).** The signed-in user picks the folder. Cheap to run and a small code change. Isolation depends on Charter's code, so it is guarded by tests that try to cross over.
2. One Charter container per person behind a router. Stronger isolation, but it needs a launcher, a volume per person, and memory for each. Too heavy for a few testers.
3. One shared workspace. Simplest, but not what was asked for.

For signing in:

1. **In the app, using Authlib (chosen).** One process, no extra container, and the login can show the person's name and e-mail. Follows the pattern in IBM's own Flask sample.
2. `oauth2-proxy` in front. No code, but another container, and the app would still need to learn who is signed in to choose a workspace.

## Design

### Settings

Hosted mode is on when `CHARTER_REQUIRE_AUTH=1`. Then all of these are required, and startup fails with a message naming any that are missing:

`CHARTER_OIDC_DISCOVERY_URL` (App ID's `.well-known/openid-configuration` address), `CHARTER_OIDC_CLIENT_ID`, `CHARTER_OIDC_CLIENT_SECRET`, `CHARTER_SECRET_KEY` (signs the session cookie), and `CHARTER_ALLOWED_EMAILS` (comma separated). The public host name goes in the existing `CHARTER_ALLOWED_HOSTS`.

Setting the OIDC variables without `CHARTER_REQUIRE_AUTH` is an error too, so a half-configured server never starts open. Hosted mode with `CHARTER_MEETINGS_DIR` set is an error.

### Signing in

New module `auth.py` and blueprint `web/auth.py`, using Authlib's Flask client:

- `GET /login` starts the flow (state, nonce, PKCE) and sends the person to App ID. It remembers the page they wanted, as a local path only.
- `GET /auth/callback` exchanges the code, validates the ID token and nonce, reads `sub`, `email` and `name`, and applies the allow-list. If the e-mail is missing, not on the list, or the token says `email_verified` is false, the person gets a plain "not on the access list" page (403) and no session is created. Otherwise the session stores `uid`, `email` and `name`.
- `POST /logout` clears the session. App ID's own session stays, so signing in again may need no password.
- `GET /healthz` returns 200 `ok` with no sign-in, for the proxy's health check.
- A `before_request` guard sends anyone without a session to `/login` for page requests, and returns 401 for other methods. Only `/healthz`, `/login`, `/auth/callback` and static files are exempt.
- The session cookie is signed, `Secure`, `HttpOnly` and `SameSite=Lax`, and lasts 12 hours. Werkzeug's `ProxyFix` makes Charter trust the proxy's forwarded host and scheme, so the callback address is built correctly. Charter's existing host and origin checks still apply to every request.

### Private workspaces

- `uid` is the first 32 hex characters of the SHA-256 of App ID's `sub`. It is safe in a path and does not reveal the e-mail.
- In hosted mode `root()` returns `data/users/<uid>/`, creating it on first use, and writes `profile.json` there with the e-mail and name. Outside hosted mode it returns `data/` as today.
- Because every route already finds projects through `root()`, project pages, tags, tasks, notes, deletion and the new-project routes become per person with no change to each one. A project id from another person's workspace is simply not found (404).
- The places that look at all data move to a helper that lists every workspace folder: the background task sync, the leftover-deletion sweep at startup, and `flask configure-trackers`.
- Documents need no change: they live in each project's `docs/` folder, so they are already inside the person's workspace.

### Testing

Existing tests must pass unchanged, because hosted mode is off by default. New tests use a stand-in for the OIDC provider and cover: signed-out requests redirect or get 401; the allow-list admits and refuses; a token with `email_verified` false is refused; two people see only their own projects, tags and tasks; a person asking for another's project, note, document or delete URL gets 404 and nothing changes; the background sync covers both people's projects; cookie flags; open redirects through `next` are refused; hosted mode refuses to start with missing or conflicting settings; `/healthz` stays open. A real sign-in against App ID is part of the deployment design.

## Left to the builder

Wording and layout of the "not on the access list" and sign-in pages, a small signed-in banner with a **Sign out** button, library versions (checked on PyPI before pinning), and test layout.

## Calls I made (please check)

- The settings names and the `CHARTER_REQUIRE_AUTH` switch that makes a missing setting fail closed.
- Allow-list by e-mail, case-insensitive, from an environment variable (no admin screen).
- A 12-hour session, and a logout that does not end the App ID session.
- Workspace id as a hash of `sub`, not the e-mail.
- No data migration for hosted mode: a new hosted install starts empty.
- Meetings and hosted mode cannot be combined.
- Calendar and due dates follow the server's time zone (`TZ`), the same for everyone, because Beads reads a date-only due date in the server's zone. A tester in another zone may see a date a day off near midnight. Per-person zones are out of scope.
- The sidebar quick links (`quick-links.json`) and the import staging folder live in each person's workspace, so they are per person with no extra code. Pages shown before sign-in never read a workspace, so they show no quick links.
- A hosted install starts empty: projects in the single-user `data/` folder are not shown. People bring projects in with **Import** or by copying a project folder into their workspace.
