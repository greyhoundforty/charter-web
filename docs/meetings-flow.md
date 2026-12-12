# Bringing Outlook meetings into Charter

Charter can show your day's meetings on each project's Engagements calendar. A Power Automate flow writes the meetings to a OneDrive folder each morning, and Charter reads that folder. Charter never signs in to Microsoft and makes no network calls for this.

Some company tenants restrict Power Automate flows or the Outlook connector. Check that you can create this flow before relying on it.

## 1. Create the flow

Make a **Scheduled cloud flow** that runs every day at about 06:00, then add three steps.

1. **Get calendar view of events (V3)** (Office 365 Outlook). Start time: `startOfDay(utcNow())`. End time: `addDays(startOfDay(utcNow()), 1)`. Set your own time zone if the connector offers it.
2. **Select**. From: the `value` of step 1. Map these keys (the left side is the key Charter reads):

   | Key | Value (dynamic content) |
   |---|---|
   | `id` | ID |
   | `series` | Series master ID (leave empty for one-off meetings) |
   | `title` | Subject |
   | `start` | Start time, formatted `yyyy-MM-ddTHH:mm:ss` |
   | `end` | End time, same format |
   | `location` | Location |
   | `organizer` | Organizer |
   | `attendees` | A list of attendee addresses |
   | `body` | Body preview |

3. **Create file** (OneDrive for Business). Folder: the one Charter will read. File name: `meetings-@{formatDateTime(utcNow(),'yyyy-MM-dd')}.json`. File content:

   ```json
   {
     "version": 1,
     "date": "@{formatDateTime(utcNow(),'yyyy-MM-dd')}",
     "timezone": "America/New_York",
     "meetings": @{body('Select')}
   }
   ```

Use your own time zone name, and make the times in step 2 local to it.

## 2. File format

One file per day, named `meetings-YYYY-MM-DD.json`:

```json
{
  "version": 1,
  "date": "2026-12-14",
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
      "body": "Plain-text agenda"
    }
  ]
}
```

`id` and `start` are required. Unknown fields are ignored. A file with the wrong `version`, invalid JSON, or over 5 MB is skipped with a warning in the server log, and so is any meeting without a usable `id` or `start`. Titles and agendas are shortened to 200 and 5,000 characters, and a meeting keeps at most 50 attendees.

## 3. Point Charter at the folder

Set `CHARTER_MEETINGS_DIR` to the synced OneDrive folder before starting Charter. Without it the feature is off and nothing about meetings appears. See the README for the Docker setup.

Charter imports at startup and every five minutes. A meeting already imported is never changed, so re-running the flow is harmless, and meetings stay in Charter after OneDrive removes the files. They are stored in `data/.meetings/`.

## 4. Using it

Open **Meetings** in the sidebar. Each new meeting shows a suggested project when its recurring series was confirmed before, when a confirmed keyword is in its title, or when a project's name is in its title. Confirm the suggestion or pick a project, and add a title keyword if you want future meetings with it matched. Assigned meetings appear on the project's Engagements calendar. Select a day, then use **Make task** (a task due that day) or **Add note** (a note with the time, attendees and agenda). If you delete a project, its meetings return to the Inbox.

## Docker

Compose does not mount the folder by default, because a bind mount needs a path on your machine. Add a `compose.override.yaml` next to `compose.yaml`, and Compose picks it up on its own:

```yaml
services:
  charter:
    environment:
      CHARTER_MEETINGS_DIR: /meetings
    volumes:
      - type: bind
        source: /path/to/your/synced/OneDrive/folder
        target: /meetings
        read_only: true
```

The folder must be somewhere Docker can see. On macOS that includes your home folder. Keep `compose.override.yaml` out of git, because it holds a path on your machine.
