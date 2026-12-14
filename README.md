# Charter

[![CI](https://github.com/greyhoundforty/charter-web/actions/workflows/ci.yml/badge.svg)](https://github.com/greyhoundforty/charter-web/actions/workflows/ci.yml)

**A local workspace for keeping track of client engagements.** One place per client for the links you always hunt for, the notes you take, the documents you collect, the tasks you owe, and a calendar that shows how often you have actually been in touch.

Everything lives in plain files in a folder on your machine. There is no database server, no account, and nothing leaves your computer.

![The project directory](docs/screenshots/projects.png)

## What you get

- **A project per client**, shown on the Projects page as a collapsed card in its own colour, so a long client list fits on one screen. Open a card for the links you use most (CRM record, deal tools, shared folder) and the project's tags.
- **Resource tags** that link to the right documentation, set once and shared across projects.
- **Markdown notes** and **uploaded documents** for each project.
- **Tasks** backed by [Beads](https://github.com/gastownhall/beads), with a **Task Dashboard** that lists every open task across every client, by priority.
- **An engagements calendar** per project. Tasks sit on a month grid by due date, completed work sits on the day it was done, and a 12-month strip shows at a glance which clients you have gone quiet on.
- **Safe deletion** of projects you no longer need.

| Project page | Engagements calendar |
|---|---|
| ![A project page with links, tags and notes](docs/screenshots/project.png) | ![The engagements calendar](docs/screenshots/engagements.png) |

![The Task Dashboard](docs/screenshots/tasks.png)

## Quick start

### With Docker Compose (recommended)

You need Docker with the Compose plugin.

```sh
git clone https://github.com/greyhoundforty/charter-web.git
cd charter-web
printf 'CHARTER_UID=%s\nCHARTER_GID=%s\n' "$(id -u)" "$(id -g)" > .env
echo 'CHARTER_TZ=Europe/London' >> .env      # use your own time zone
mkdir -p data
docker compose up --build -d
```

Open <http://localhost:8080>. Your data is the `./data` folder.

Set `CHARTER_TZ` to your own [time zone](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones) before the first start, so calendar dates match your day, and then leave it alone: see [Time zones](#time-zones).

### Without Docker

You need Python 3 (developed on 3.12 and 3.13) and the Beads CLI, `bd` 1.3.0, on your `PATH`. Install it from the [Beads releases](https://github.com/gastownhall/beads/releases).

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/gunicorn --bind 127.0.0.1:8080 --threads 4 --timeout 120 --no-control-socket wsgi:app
```

Open <http://localhost:8080>. Data goes in `./data` unless you set `CHARTER_DATA`. Stop the server with Ctrl-C.

Always start the server as `wsgi:app`, which also starts the background task sync and compiles the templates, and do not use gunicorn's `--preload`.

## Using Charter

### Projects, links and tags

Each project is a card on the Projects page. Cards start collapsed, each outlined in its own colour. Choose a card to open it and see its tags and links, or choose the project's name to go straight to the project. A client keeps its colour when you add others, and any eight clients in a row get eight different colours. Long names are shortened on the card and shown in full on the project page.

Choose **New project**, name the client, and fill in any links you have. Leave the others blank and add them later with **Edit links**. **Add custom link** adds a project-specific link.

Tags describe what a project is about, for example `powervs`. Each new tag links to a documentation search for its name, and **Tag directory** lets you point a tag at a better page once for every project that uses it.

The default link fields come from [`seed/links.json`](seed/links.json), and new tags link to an IBM Cloud documentation search. Both are defaults for IBM Cloud sellers and are easy to change: edit the JSON file, or the `docs_search` function in [`web/tags.py`](web/tags.py).

### Notes and documents

**Notes** are Markdown, shown rendered on the project page, and editing warns you if the note changed since you opened it. **Documents** are any files you upload; they download as attachments.

### Tasks and the Task Dashboard

Each project has its own Beads task list. Add tasks on the project's **Tasks** tab, close them with one click, and see all open work across all clients on the **Task Dashboard**, filtered by project or status.

Pages read a saved copy of each task list, so they stay fast. The copy refreshes every five minutes in the background and whenever you change a task. **Sync now** refreshes immediately, which is useful after using `bd` on the command line in a project's `tasks` folder.

### Engagements calendar

The project's **Engagements** tab puts its tasks on a calendar, for a longer-term view of how often you are engaging with the client.

- An open task sits on its due date. A completed task sits on the day it was closed. Overdue tasks are red.
- The numbers at the top show your last engagement, the next one scheduled, how many tasks are overdue, and how many you finished in the last 90 days.
- The **Last 12 months** strip shows done and planned counts per month, so a quiet month stands out. Choose a month to open it.
- Choose a day to see its tasks. There you can add a task with that date already filled in, move a task to another date, or take it off the calendar without deleting it. Tasks with no date are listed under **Unscheduled tasks** with a **Schedule** button.
- A due date set outside Charter with `bd update TASK-ID --due 2026-12-20` appears after the next sync.

#### Time zones

Dates are calendar days in the server's time zone, the same zone `bd` uses to read a date-only due date. Docker containers run in UTC unless you set `CHARTER_TZ` (see the quick start). Choose your zone once: `bd` stores a date-only due date as a moment in the zone it ran in, so changing the zone later moves existing due dates by a day.

### Meetings from Outlook

Optionally, a Power Automate flow can write your day's meetings to a OneDrive folder, and Charter shows them in an **Inbox** where you assign each one to a project. Assigned meetings appear on the project's calendar, and you can turn one into a task or a note. Set `CHARTER_MEETINGS_DIR` to turn it on. [Setting up the flow](docs/meetings-flow.md) covers the flow, the file format and Docker.

### Importing from Charter for macOS

If you used the Charter app for macOS, **Import** on the Projects page brings its projects across. In the Mac app, open **Export Projects**, choose **JSON** and click **Export…**; then pick that file on the import page. You get a preview before anything is created, with a checkbox for each project.

- **What comes across:** names, tags, the ISC, GTM and OneDrive links (as quick links), notes with their original dates, and tasks with their created and completed dates. Meetings become tasks on their dates, so they show on the Engagements calendar.
- **What goes in one note:** anything with no place here (stage, deal value, target close date, contacts, checkpoints, playbooks, the meetings' summaries and attendees, task section names, cancelled meetings) is written into a note called "Imported from Charter for macOS", so nothing is lost.
- **Not included:** documents (the export has none) and task due dates (the Mac app's export does not write them).
- **Duplicates:** a name that already exists starts unticked; if you import it anyway it is named "(imported)". Importing the same file twice never overwrites anything.
- **Batches:** each project takes about six seconds, so one click imports up to 10 projects, fewer if they are large (it stops starting new ones after about a minute of work). If you ticked more, the result page offers the next batch. Wait for the page to finish rather than clicking again: a second click while one is running is held until the first is done, and never imports anything twice.
- **Size limit:** a file can hold up to 100,000 notes, tasks and meetings in total, and 500 projects.
- **Problems:** anything skipped or changed (an unusable link, a date that could not be read) is listed as a warning on the preview and the result. A project that fails part way is removed and reported, and the others carry on.

### Quick links in the sidebar

To pin addresses you use all the time (an intranet, a knowledge base, a docs site) under the sidebar, put them in `quick-links.json` in the data folder:

```json
[
  {"label": "Company intranet", "url": "https://intranet.example.org/"},
  {"label": "Cloud docs", "url": "https://docs.example.org/"}
]
```

They open in a new tab, in the order listed, up to 20. Only `http` and `https` addresses are used, and a missing or damaged file just means no links. The file is yours: it stays out of the repository.

### Hosted mode for a few colleagues

Charter can also run on a server for several people, each signed in and each with their own private projects, notes, tasks and documents. It is off unless you set it up, and it needs HTTPS in front. See [Hosted mode](docs/hosted.md).

### Deleting a project

Open the project and choose the trash can icon at the top right. The confirmation page lists what will go. Deleting removes the whole project folder, including its task list, and cannot be undone. Tags are shared and stay. If removal fails part way, Charter names the leftover `.deleting-…` folder in your data directory, which is safe to delete by hand, and finishes the job when it next starts.

## Your data

Each project is a folder under the data directory:

```text
data/
  tags.json                  # tag name -> documentation URL, shared by all projects
  acme-corp-1a2b3c4d/
    project.json             # name, creation time, tags
    links.json               # this project's links
    notes/                   # one Markdown file per note, with a small JSON header
    docs/                    # uploaded documents
    tasks/.beads/            # this project's Beads task list (an embedded Dolt database)
    .charter-issues.json     # saved copy of the task list that pages read
```

**Back up** by stopping Charter, finishing any `bd` commands, and copying the whole data directory, including hidden files.

Do not run a container and a native process on the same data directory at the same time. On macOS with Colima's SSHFS mounts we also saw a task written on the host go missing when read from the container, so run natively there.

## Configuration

| Variable | Applies to | Default | What it does |
|---|---|---|---|
| `CHARTER_DATA` | native | `./data` | Data directory |
| `CHARTER_PROJECTS_DIR` | Compose | `./data` | Host folder mounted as the data directory. On macOS it must be somewhere Docker can see, such as under your home folder |
| `CHARTER_PORT` | Compose | `8080` | Port on `127.0.0.1` |
| `CHARTER_UID`, `CHARTER_GID` | Compose | `1000` | The user the container runs as, so it owns the files it writes. Set both to your own IDs |
| `CHARTER_TZ` | Compose | `UTC` | Time zone for calendar dates |
| `TZ` | native | your machine's | Time zone for calendar dates |
| `CHARTER_MEETINGS_DIR` | native, Docker | off | Folder that holds the daily `meetings-*.json` files. In Docker it is the path inside the container, `/meetings` with the override in [the flow guide](docs/meetings-flow.md#docker) |
| `CHARTER_REQUIRE_AUTH`, `CHARTER_OIDC_DISCOVERY_URL`, `CHARTER_OIDC_CLIENT_ID`, `CHARTER_OIDC_CLIENT_SECRET`, `CHARTER_SECRET_KEY`, `CHARTER_ALLOWED_EMAILS` | both | off | Hosted mode: sign-in through an OpenID Connect provider such as IBM Cloud App ID, and a private workspace per person. All are required together. See [Hosted mode](docs/hosted.md) |
| `CHARTER_ALLOWED_HOSTS` | both | none | Extra host names Charter will answer to, comma separated. See [Security](#security) |

## Security

Charter is a single-user tool for your own machine. **It has no login.** Anyone who can reach the port can read and change everything.

- It listens on `127.0.0.1` only. Compose publishes the port on loopback.
- It refuses requests addressed to anything other than `localhost`, `127.0.0.1` or `::1`, which stops a web page you visit from using DNS rebinding to reach it. To use another name, such as a LAN or Tailscale host name, list it in `CHARTER_ALLOWED_HOSTS`. The refusal message tells you so.
- Form submissions from other web sites are rejected.
- Do not expose Charter on a network or behind a reverse proxy unless you add authentication in front of it.

## Updating and restarting

After pulling new changes, restart Charter to pick them up. Started as `wsgi:app`, it compiles all its templates at startup, so a running server keeps working with the version it started with until you restart it. A server started any other way, for example with `flask run` or `gunicorn 'app:create_app()'`, reads templates lazily and can fail with HTTP 500 after an update.

```sh
docker compose up --build -d                       # Docker: rebuild and restart
```

For a native daemon, stop it, wait for it to exit, and start it again:

```sh
.venv/bin/gunicorn --daemon --pid .venv/charter-web.pid --log-file .venv/charter-web.log \
  --bind 127.0.0.1:8080 --threads 4 --timeout 120 --no-control-socket wsgi:app
kill "$(cat .venv/charter-web.pid)"                # stop it again later
```

The log file records the traceback for any server error.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| A page shows "Internal Server Error" right after an update | The server was not started as `wsgi:app`, so it read a newer template than its code. Restart it, as `wsgi:app`. If it now fails at startup with a template error, the new template itself is broken, and the error names it. |
| 403 "This host name is not allowed" | You opened Charter by a name other than `localhost` or `127.0.0.1`. Add it to `CHARTER_ALLOWED_HOSTS`. |
| Docker logs show `PermissionError` creating files in `/data` | The container user cannot write to the data folder. Set `CHARTER_UID` and `CHARTER_GID` to your own IDs. On macOS also keep the data folder under your home folder, because other paths such as `/tmp` are not visible to Docker's VM. |
| The tasks list says "Sync failed" | `bd` could not read the project's task list. The last good list is kept. Check that `bd` is installed (`bd version`), then use **Sync now**. |
| Calendar dates are a day off | The server's time zone differs from the one the dates were entered in. See [Time zones](#time-zones). |
| A task added with `bd` does not appear | Use **Sync now** on the Tasks tab, or wait for the next five-minute sync. |

## Development

Charter is a small Flask application with no database server and no JavaScript framework. To run the checks:

```sh
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest          # needs bd on your PATH for the integration tests
.venv/bin/ruff check .
```

Every push and pull request runs the same lint and tests on Python 3.12 and 3.13, and builds the Docker image and uses it. See [`docs/development.md`](docs/development.md) for how the code is laid out, how tasks are synced, and how this repository tracks its own issues.

## License

Charter is licensed under the [Apache License 2.0](LICENSE). You may use, change and share it as long as you keep the
license and the [`NOTICE`](NOTICE) file. The license also gives you an explicit patent grant from the contributors.

## Credits

Icons are from [`@carbon/icons`](https://github.com/carbon-design-system/carbon/tree/main/packages/icons) 11.93.0 (Apache 2.0); its license is in [`static/icons/LICENSE`](static/icons/LICENSE). Task tracking is by [Beads](https://github.com/gastownhall/beads) (MIT), which the Docker image downloads at build time. Charter is built on [Flask](https://flask.palletsprojects.com/) (BSD-3-Clause), [gunicorn](https://gunicorn.org/) and [markdown-it-py](https://github.com/executablebooks/markdown-it-py) (MIT).
