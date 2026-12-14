# Importing projects from Charter for macOS

Status: draft, waiting for approval. Nothing is built yet.

## Intent

You have a body of client work in the macOS Charter app (`greyhoundforty/charter-app`) and want it in this web app. That app already has an **Export** command that writes one JSON file. Add an **Import** button to the web app that reads that file, shows what it contains, and creates the chosen projects with their links, tags, notes and tasks.

## Goals

- An **Import** button next to **New project** leads to an import page: choose the file, see a preview, confirm.
- Each chosen project is created with its name, tags, quick links, notes (with their original dates) and tasks (with their original created, completed and due dates).
- Meetings from the macOS app become tasks, so they show on the Engagements calendar on the right day.
- Everything the web app has no place for (stage, deal value, target close date, opportunity and account, contacts, checkpoints, applied playbooks, cancelled meetings) goes into one note per project, "Imported from Charter for macOS", so nothing is lost.
- Anything skipped or changed is reported by name. A bad project never stops the others.

## Non-goals

- Documents (the export has none; it only carries a OneDrive link), CSV import, merging into an existing project, syncing, or exporting back to the macOS app.
- New fields on projects in the web app.

## Anti-goals

- Dropping data without saying so.
- A half-made project left behind when something fails.
- A hostile or damaged file hanging or crashing the server, or running markup in a note.
- Importing the same project twice by accident.

## Constraints

- The export format, from `Charter/Services/ExportModels.swift` in the macOS app: `{"exportVersion": "1", "exportDate": ISO 8601, "projects": [...]}`. Each project has `name`, `accountName`, `opportunityID`, `stage`, `isPOC`, `isStarred`, `estimatedValueCents`, `targetCloseDate`, `tags`, `iscOpportunityLink`, `gtmNavAccountLink`, `oneDriveFolderLink`, `contacts`, `tasks`, `notes`, `engagements`, `checkpoints`, `appliedPlaybooks`. Dates are ISO 8601 with no fractional seconds. The Swift decoder treats most fields as optional, so this importer must too.
- The export has gaps this importer cannot fix: tasks carry no due date, and projects carry no id, creation date, summary, custom links, custom fields or folder. A `dueDate` on a task is read if a later export adds one.
- Beads (`bd import`, version 1.3.0) keeps `created_at`, `closed_at` and `due_at` from JSONL rows. A new project's Beads database is created by `bd init`, which takes a second or two.
- The Docker image copies a fixed list of top-level modules (guarded by `tests/test_packaging.py`); new modules go in that list and `.dockerignore`.
- The importer reads files from people, so it follows the same rules as the meetings import: Flask-free modules, strict limits, and every skipped item reported.
- Hosted mode (separate design) gives each person their own workspace through `root()`; the import must work through `root()` so it lands in the signed-in person's workspace.

## Approaches considered

For carrying the file from the preview to the confirmation:

1. **Save the upload in a hidden folder and refer to it by a random token (chosen).** The preview and the confirm step read the saved copy. It is deleted when done, or after 24 hours.
2. Put the whole file in a hidden form field. Breaks on large exports.
3. Import straight away with no preview. Gives no chance to skip a project or spot duplicates.

For long imports: **import synchronously, at most 10 projects per confirmation (chosen)**, and keep the rest staged for another click. Each project takes about 6 seconds with real Beads (measured), and the page waits for the whole batch. (The first version said the server's 120-second request timeout was the limit; the review showed it does not cut a running request, so batches are sized by work instead.) A background job with a progress page is more machinery than a one-off import needs.

## Design

### Pages

- **Projects page:** an **Import** button beside **New project**.
- `GET /import`: a file chooser (`.json`) and a short explanation of where the file comes from.
- `POST /import`: reads the file, validates it (see Limits), saves it under `<workspace>/.imports/<token>.json` (the token is 32 random hex characters), and redirects to the preview. A file that is not a valid export shows the reason on the same page.
- `GET /import/<token>`: the preview. One row per project with a checkbox, its counts (notes, tasks, meetings), warnings, and a badge when a project with that name already exists. Projects with problems cannot be ticked; duplicates start unticked, everything else ticked.
- `POST /import/<token>`: imports the ticked projects (at most 10), then shows the result: for each project a link to it, the counts imported, and any warnings or the error. If projects remain, a button imports the next batch. When none remain, the saved file is deleted. An unknown or expired token is a 404.

### Mapping

| From the export | In the web app |
|---|---|
| `name` | project name (cut to 120 characters, with a warning) |
| `tags` | tags, normalised like typed tags; unusable ones skipped with a warning |
| `iscOpportunityLink`, `gtmNavAccountLink`, `oneDriveFolderLink` | quick links "IBM Sales Cloud", "GTM Navigator", "OneDrive folder"; only plain http(s) addresses, others reported |
| `notes` | notes with their original created date; a missing title becomes "Imported note"; content is kept as Markdown |
| `tasks` | Beads tasks (priority P2), open or closed with the original `createdAt` and `completedAt`; the section name goes in the description; a `dueDate`, if present, becomes the due date |
| `engagements` held | closed tasks on that date; title from `title`, else the start of the summary; description holds the summary, kind and contacts |
| `engagements` scheduled | open tasks due that date |
| `engagements` cancelled | not imported; counted in the details note |
| everything else | one note, "Imported from Charter for macOS", with the export date, stage, account, opportunity ID, proof-of-concept and starred flags, estimated value, target close date, contacts (name, title, e-mail, type), checkpoints with their state, applied playbooks, and the cancelled meetings. All text from the file is escaped so it shows as plain text |

### Limits

At most 500 projects in a file; per project at most 2,000 each of notes, tasks and meetings; note text cut at 200,000 characters, task titles at 200, descriptions at 5,000, each with a warning. The existing 25 MB upload limit applies. A file nested too deeply, not UTF-8, or without `exportVersion` `"1"` is refused with a clear message.

### Duplicates and failure

A project whose name matches an existing one (ignoring case) is flagged. If imported anyway, it is named "<name> (imported)", with a number added if that exists too. Importing the same file twice therefore never overwrites anything. If creating a project fails part way (for example, Beads is unavailable), the half-made project is deleted, the error is shown for that project, and the rest continue.

### Testing

Unit tests build fictional export files covering missing and null fields, bad types and dates, limits and hostile input, and check the mapping function by function. Web tests use the fake tracker for the whole flow, including duplicates, the 10-project batches, expiry and bad tokens. One test against the real Beads checks that the dates survive, and that a held meeting lands on the right day of the calendar.

## Left to the builder

Layout and wording of the three pages, the exact text of the warnings, and the exact JSONL row fields Beads needs (confirmed by running `bd import` on a scratch project).

## Calls I made (please check)

- Meetings become tasks, not notes, so they appear on the calendar.
- Imported tasks get priority P2, since the macOS app has none.
- Cancelled meetings are counted in the details note, not imported.
- The upload is staged on disk with a token, and expires after 24 hours.
- At most 10 projects per confirmation.
- A task `dueDate` is read if present, though today's export has none. A small change to the macOS app's export would add it.
