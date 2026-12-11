# Charter Web

A local, folder-backed workspace for client projects. The project directory shows each project's saved IBM Sales Cloud, GTM Navigator, and Box links. Open a project to upload documents, write Markdown notes, or manage Beads tasks. The Issues dashboard lists all Beads issues in priority order. Combine the project and status filters to see open, in-progress, or closed work.

## Run locally on macOS

The app and the host Beads CLI can both use the same `./data` directory directly. Use this mode with a Colima SSHFS mount. A host-write/container-read test on that mount lost a disposable issue. Stop any container serving this data before starting the native process.

With Beads 1.3.0 and Python 3.10+ installed, run from the checkout:

```sh
docker compose stop charter
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/gunicorn --bind 127.0.0.1:8080 --threads 4 --timeout 120 --no-control-socket wsgi:app
```

The native app defaults to `./data`. Set `CHARTER_DATA` to use a different host directory. Open [Charter on localhost](http://localhost:8080). To stop a foreground server, press Ctrl-C. If started with `--daemon --pid .venv/charter-web.pid`, run `kill "$(cat .venv/charter-web.pid)"` from the checkout.

### Restart after updating

Gunicorn loads the code once, and each template is read from disk the first time its page renders. After you pull or switch commits, restart the server. A process left running through an update serves old code with new templates, and project pages fail with HTTP 500 (`BuildError: Could not build url for endpoint ...`). To restart a daemonized server, stop it, wait for it to exit, then start it again:

```sh
kill "$(cat .venv/charter-web.pid)"
.venv/bin/gunicorn --daemon --pid .venv/charter-web.pid --log-file .venv/charter-web.log \
  --bind 127.0.0.1:8080 --threads 4 --timeout 120 --no-control-socket wsgi:app
```

Always start the server as `wsgi:app`. It enables the background issue sync, which `app:create_app()` does not. Do not use `--preload`: the sync thread would start in the master process and not survive the fork. The log file records tracebacks for 500 errors. With Docker Compose, rebuild instead: `docker compose up --build -d`.

### Host names

Charter answers only requests addressed to `localhost`, `127.0.0.1` or `::1`. This stops a web page you visit from using DNS rebinding to reach the app on your machine and read or delete projects. To open Charter under another name, such as a LAN or Tailscale host name, list it before starting the server:

```sh
CHARTER_ALLOWED_HOSTS=charter.lan,laptop.local .venv/bin/gunicorn ... wsgi:app
```

A request to any other name gets a 403 that names this variable. With Docker Compose, set `CHARTER_ALLOWED_HOSTS` in your environment or `.env` file.

## Run with Docker Compose

On Linux, use a local bind mount for direct host and container access. On a Mac using Colima with SSHFS, run the native command above for host-side Beads access.

```sh
mkdir -p data
CHARTER_UID=$(id -u) CHARTER_GID=$(id -g) docker compose up --build -d
```

Open [Charter on localhost](http://localhost:8080). Set `CHARTER_PORT` to change the host port. Compose binds to loopback for single-user access. Compose bind-mounts the local `./data` directory. Set `CHARTER_PROJECTS_DIR` to use a different existing directory. For repeat builds, save `CHARTER_UID` and `CHARTER_GID` with your numeric user and group IDs in the local `.env` file. The host and the container then have the same access to private tracker files.

## Links and resource tags

Use **Edit links → Add custom link** for project-specific URLs. Use **Edit tags** to attach or remove resource tags, or choose tags during onboarding. Each new tag starts with an IBM Cloud Docs search for its name. Open **Tag directory** to set a different documentation URL for every project using that tag. The shared mappings live in `tags.json` at the root of the data directory.

## Project files

Each new project gets a directory under `./data` on the host (mounted at `/data` in the container) named with its project slug and a unique suffix.

```text
project-name-xxxxxxxx/
  project.json       # Display name and creation timestamp
  links.json         # Copied from seed/links.json during onboarding
  docs/              # Uploaded documents
  notes/             # Markdown files with title, ISO timestamps and optional Bob source in an HTML comment
  tasks/.beads/      # Independent embedded Dolt issue database
```

Edit `seed/links.json` and rebuild to change the link fields for future projects. Notes display UTC creation and update times. For a consistent backup, stop the service, finish any host-side Beads commands, and copy the entire host data directory including hidden files.

## Use Beads directly

Use Beads 1.3.0 on the host to match the bundled CLI. From the Charter checkout, substitute the folder name shown by `ls data`.

```sh
ls data
cd data/PROJECT_DIRECTORY/tasks
bd ready
bd create 'Confirm scope' -t task
```

Each tasks directory is a Git repository with its own `beads.role`. Onboarding sets the role to `maintainer`. The dashboard and Tasks tab read a saved issue list from each project's `.charter-issues.json`. The web process (`wsgi:app`) starts a background refresh cycle when it starts, so do not run gunicorn with `--preload`, and reads local Beads trackers every five minutes. Page views only read the saved list. **Sync now** refreshes immediately and respects the dashboard project filter. If a tracker is unavailable, the app keeps its last successful results. The open dashboard updates its results automatically, preserving filters and issue drafts.

Choose **New issue** on the dashboard, enter a title, select a project, and choose P0–P4 (default P2). The new issue is saved to the selected project's Beads tracker and shown in its open issues.

#### Migrating an existing Compose volume

Before recreating the old container with the new Compose file, stop it and copy the data into an empty host directory. The old named volume remains available as a backup.

```sh
docker compose stop charter
mkdir data                    # Use a fresh destination
docker compose cp charter:/data/. ./data
CHARTER_UID=$(id -u) CHARTER_GID=$(id -g) docker compose build
docker compose run --rm charter flask --app app configure-trackers
docker compose up -d
```

The migration command preserves explicit project roles. Development issues for Charter itself use the repository's separate Beads workspace in `.beads/`, not the per-project trackers under `data/`.

### Charter's own issues

The issue database is stored in this GitHub repository under the hidden ref `refs/dolt/data` (plus a `__dolt_remote_info__` branch). It does not appear in the checkout. `.beads/config.yaml` records the remote as `sync.remote`.

```sh
bd bootstrap     # on a fresh clone: restore the database from GitHub
bd sync          # pull, check for conflicts, and push
bd dolt push     # publish after you finish work; nothing pushes automatically
```

`.beads/issues.jsonl` is a readable export of the same issues. `bd bootstrap` falls back to it when no Dolt data is found, and `bd init --from-jsonl --prefix charter` restores from it directly. Refresh it with `bd export -o .beads/issues.jsonl` and commit the result. Leave the `__dolt_remote_info__` branch alone, and do not commit `.beads/embeddeddolt/`.

## Delete a project

Open the project and choose **Delete this project…** at the bottom of the page. The confirmation page lists the notes, documents, Bob conversations and tasks that will be removed. Choosing **Delete project permanently** removes the project's whole folder, including its Beads tracker. Nothing is kept in a trash folder, so this cannot be undone. Resource tags are shared and stay. Charter refuses while Bob is answering one of the project's conversations; try again when the reply arrives.

The folder is first renamed to a hidden `.deleting-NAME-xxxxxxxx` name, so the project leaves every list at once, and then removed. If the removal fails part way, Charter says so and names the leftover folder in the data directory, which is safe to delete by hand. Symlinks inside a project are removed, never followed.

## Verification

The smoke test uses temporary project folders and real Beads databases.

```sh
docker compose run --rm -v "$PWD/tests:/app/tests:ro" charter python tests/smoke.py
```

To run natively, install the dev tools and run pytest and ruff (needs `bd` on PATH):

```sh
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
.venv/bin/ruff check .
```

Icons are from `@carbon/icons` 11.93.0. Its license is included in `static/icons/LICENSE`.

## Project conversations with Bob

Open **Ask Bob** on the Issues dashboard and choose a project, or open **Bob chats** within the project. Charter saves the question before starting Bob and records the reply or failure in the same conversation. Search any past question in the project’s Bob chats, open the thread, and send a follow-up.

Each conversation is a timestamped JSON file under `data/PROJECT_DIRECTORY/conversations/`. Include this directory in project backups. History remains readable independently of Bob. Each Send starts a local `bob acp` process with the selected project as its workspace and supplies the earlier questions and replies from that conversation, newest first up to about 24,000 characters. When older turns are left out, the prompt says how many. Charter requests Ask mode and declines interactive tool approvals.

For live replies, the Charter server needs IBM Bob Shell on its PATH, a signed-in Bob user, and a trusted project workspace. Launch Bob interactively in the project directory to complete sign-in and review workspace trust. On macOS use the native Charter process to access your local installation. The stock Docker image supports viewing saved chats and requires its own Bob installation and configuration to send prompts.

### Saving Bob's answers as notes

Under each Bob reply, **Save as note** opens the note editor with the title set to the first line of the question that produced the reply and the body set to Bob's reply, unchanged. Edit it, for example to drop an opening "Let me look that up", and choose **Save note**. Nothing is saved until you do. **Save conversation as note**, at the top of a chat, does the same for the whole conversation as a Markdown transcript. Replies and questions are quoted as written, and turns that failed are left out.

A note saved this way records where it came from in its header, `"source": {"conversation": "<id>", "turn": 0}`, with no `turn` for a whole conversation. The note shows a **From Bob chat** link back to the conversation. The conversation marks each reply and the conversation itself with **Saved as** links to the notes made from them. Editing a note keeps its source. The note is an independent copy: later edits to it do not change the chat, and the chat is never changed by saving. You can save the same reply more than once.

### Bob troubleshooting

A failed turn is saved with the reason. Charter shows Bob's own details, and the server log has the full error.

- **"Bob rejected the API key in the BOB_API_KEY environment variable"**: Bob uses `BOB_API_KEY` in preference to your Bob sign-in, and the server inherits it from the shell that started it. If the key is stale, every question fails even though `bob` works in your terminal. Start the server without it, or replace the key, then restart Charter:

  ```sh
  env -u BOB_API_KEY .venv/bin/gunicorn --daemon --pid .venv/charter-web.pid --log-file .venv/charter-web.log \
    --bind 127.0.0.1:8080 --threads 4 --timeout 120 --no-control-socket wsgi:app
  ```

  To fix it for good, remove or refresh the variable where your shell sets it.
- **"Bob rejected its credentials ... Sign in again"**: run `bob` in a terminal and complete the sign-in, then send the question again. No restart is needed.
- **"Charter could not start Bob Shell"**: `bob` is not on the server's `PATH`. Start the server from a shell where `bob --version` works.

