# Meetings from Outlook: design

Status: draft, waiting for approval. Nothing is built yet.

## Intent

Each morning a Power Automate flow writes that day's Outlook meetings to a OneDrive folder. Charter picks the files up, keeps the meetings, and shows them on each project's Engagements calendar. From a meeting the user can **make a task** (due on the meeting day) or **add a note** (prefilled from the meeting), so meetings turn into tracked work.

## Goals

- Meetings appear in Charter without a Microsoft login, API key or any network call from Charter.
- A meeting gets assigned to a project: Charter suggests one, the user confirms. Confirming a recurring meeting makes later occurrences suggest the same project.
- Meeting history survives OneDrive cleanup.
- "Make a task" and "add note" work from any assigned meeting.

## Non-goals

- Writing back to Outlook, or editing meetings.
- Syncing past or future days beyond what the flow writes.
- Multi-user or shared calendars.
- Running the flow for the user (this doc ships the flow recipe only).

## Anti-goals

- A wrong guess silently filing a meeting under the wrong client. Suggestions are never applied without a click.
- Meeting data, attendee addresses or the OneDrive path ending up in the public git repo. Meeting data lives only under `data/` (already ignored) and the path comes from an environment variable.

## Constraints

- Charter is local, single-user and folder-backed. All new modules stay Flask-free like `beads.py`; the web layer stays thin.
- OneDrive is already synced to this Mac (a folder under `~/Library/CloudStorage`), so Charter only reads files from a folder.
- Docker: the OneDrive folder must be mounted into the container. `compose.yaml` and the README need the new variable.
- A company tenant may block the flow. The user must confirm it can run before relying on this.

## Approaches considered

How Charter picks the files up:

1. Read live on every page load. Simplest, but nothing is kept, so history is lost on cleanup and assignments still need a store.
2. **Import on a schedule (chosen).** A background step copies new meetings into the data folder, like the Beads issue sync. History survives and pages stay fast; more code.
3. Manual import button. Least code, but depends on remembering to click.

How meetings map to projects: name matching only (silent wrong guesses), manual only (daily clicking), or **suggest then confirm (chosen)**.

## Design

### The flow (user builds it in Power Automate)

Scheduled flow, every day at about 06:00:

1. *Get calendar view of events (V3)* for today, midnight to midnight.
2. *Select* the fields below, building one list.
3. *Create file* in the OneDrive folder, named `meetings-YYYY-MM-DD.json`, with the list as content.

The file name is per day, so a run never overwrites an earlier day and OneDrive never sees a conflict.

### File format

```json
{
  "version": 1,
  "date": "2026-12-14",
  "generated": "2026-12-14T11:00:04Z",
  "timezone": "America/New_York",
  "meetings": [
    {
      "id": "AAMk...",
      "series": "AAMk...",
      "title": "Acme: network design review",
      "start": "2026-12-14T14:00:00",
      "end": "2026-12-14T15:00:00",
      "location": "Teams",
      "organizer": "Name <name@example.com>",
      "attendees": ["Name <name@example.com>"],
      "body": "plain-text agenda, trimmed"
    }
  ]
}
```

`id` is required and unique. `series` is optional (absent for one-off meetings). Times are local wall-clock in `timezone`. Unknown fields are ignored; a file with the wrong `version`, bad JSON or a missing `id` is skipped with a logged warning and never stops the import.

### Storage

Under the data directory, in a hidden folder so it is never mistaken for a project:

- `data/.meetings/meetings.json`: every imported meeting by `id`, with `project` (or empty) and `suggested` (or empty).
- `data/.meetings/rules.json`: `series id -> project id`, plus `keywords`, the words the user has confirmed for each project.

Both use the existing `JsonDoc`/`atomic_write` and a lock file, written through one module, `meetings.py`.

### Import

`MeetingImporter` (in `meetings.py`, Flask-free) reads `CHARTER_MEETINGS_DIR`. It runs in the same background thread cadence as the issue sync, and also once when the app starts. It imports each new `meetings-*.json`, adds meetings whose `id` it has not seen, and never changes one it already has (so a re-run of the flow is harmless). If the variable is unset, the feature is off and no Meetings UI appears.

### Matching and assignment

On import, a meeting is suggested a project in this order, first hit wins:

1. its `series` is in `rules.json`
2. a confirmed keyword for a project appears in the title
3. the project name appears in the title or attendee domains

Confirming a meeting stores its `series` rule and the user can add the keyword. A suggestion is only a suggestion until confirmed. A deleted project's meetings drop back to the Inbox.

### Pages

- **Inbox** (new, linked from the Projects page): unassigned meetings with a suggested project, a one-click Confirm, a project picker, and a Dismiss.
- **Project Engagements tab:** assigned meetings appear on the calendar on their day, with a different look from tasks. Selecting a day lists them with "Make task" and "Add note".
- **Make task:** creates a Beads task titled from the meeting, due on the meeting day, and records the task id on the meeting so the button shows "Task created".
- **Add note:** creates a project note titled and prefilled with date, time, attendees and the agenda, and links to it.

### Settings

`CHARTER_MEETINGS_DIR` (path). `compose.yaml` gets an optional mount and the README documents it.

## Left to the builder

- Template and CSS details for the Inbox and calendar markers.
- Exact keyword extraction from titles, if it stays simple.
- Test layout, following the existing fakes and mutation-checked tests.

## Calls I made (please check)

- File per day, written by the flow, rather than one rolling file.
- Meetings stored once, centrally, not copied into each project.
- Past days are never re-imported once seen, even if the flow rewrites a file.
- Attendee addresses are stored in `data/` only; they are never sent anywhere.
- The feature stays hidden until `CHARTER_MEETINGS_DIR` is set.
