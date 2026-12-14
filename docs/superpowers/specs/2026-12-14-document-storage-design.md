# Documents in an S3 bucket, with Garage in Compose

Status: draft, waiting for approval. Nothing is built yet.

## Intent

Project documents are the one kind of data you want to keep for years, and today they sit as plain files in `data/<project>/docs/`. Move them to an S3-compatible bucket, and run Garage (a small self-hosted S3 server) beside Charter in Docker Compose to be that bucket. Existing documents are copied across the first time it is configured.

## Goals

- Uploads, downloads, listing and project deletion work against a bucket.
- Compose starts Garage with its bucket and credentials created automatically, with no manual `docker exec`.
- Existing documents are copied into the bucket, checked, and left in place on disk.
- The same code works with any S3-compatible service (Garage now, IBM Cloud Object Storage later), chosen by settings only.
- Without S3 settings, Charter behaves exactly as today (local files), so the native quick start still works.

## Non-goals

- Notes, links, tasks and meetings stay on local disk. Only documents move.
- Multi-node Garage, public or pre-signed download links, versioning or lifecycle rules.
- Backing up the Garage volume (see Constraints).

## Anti-goals

- Losing or silently skipping a document during the copy.
- Deleting the local copies automatically.
- Starting the app with S3 half-configured and quietly writing to disk.

## Constraints

- Garage must be v2.3.0 or later for the automatic bucket and key. `dxflrs/garage:v2.6.0` was run and checked: with `--single-node --default-bucket` and three environment variables it created the layout, the bucket and a key with read, write and owner rights, and it survived a restart. The image has no shell, so setup cannot be scripted inside it.
- Garage's durability is only that of its volume. "Long term" still needs a backup of the Garage data and metadata folders; the README will say so.
- The 25 MB upload limit and the duplicate-name refusal stay as they are.
- `documents.py` stays Flask-free like `beads.py`. New root modules go in the Dockerfile COPY list and `.dockerignore` (guarded by `tests/test_packaging.py`). Dependencies are pinned to versions checked on PyPI.

## Approaches considered

1. **S3 as the document store, local disk as fallback (chosen).** One copy to trust and back up. Needs a small storage interface with two implementations.
2. Local disk as primary, mirrored to S3. Less invasive, but two copies can drift and a restore path is needed. Declined by you.

S3 client library: **boto3** (widely used, works with Garage and IBM Cloud Object Storage) over the lighter `minio` SDK or hand-written request signing. One known trap is that recent boto3 versions add checksums by default that some S3-compatible servers reject, so the client is configured to send them only when required, and a test against real Garage proves it.

## Design

### Settings (environment variables)

`CHARTER_S3_ENDPOINT`, `CHARTER_S3_BUCKET`, `CHARTER_S3_ACCESS_KEY`, `CHARTER_S3_SECRET_KEY`, and optional `CHARTER_S3_REGION` (default `garage`). The feature is on when endpoint, bucket and both keys are set. If only some are set, startup fails with a message naming what is missing.

### Code

`documents.py` (new, no Flask) with one interface and two implementations:

- `list(workspace, project) -> list[str]`, `put(workspace, project, name, fileobj) -> None`, `exists(workspace, project, name) -> bool`, `open(workspace, project, name) -> (chunks, size)`, `delete_project(workspace, project) -> None`.
- `LocalDocuments(data_dir)` keeps today's behaviour exactly.
- `S3Documents(client, bucket)` stores each document under the key `<workspace>/<project-id>/<file name>`. A workspace is one person's data: the fixed name `default` when Charter runs for a single user, and the user's id in hosted mode (see the hosted-mode design). Names are already cleaned with `secure_filename`.
- `migrate(local, s3, workspaces) -> Report` copies each workspace's project documents into the bucket and returns what it copied, skipped and failed.

`web/docs.py` and the Documents tab call the interface instead of touching the folder. Downloads stream from the bucket as an attachment, as today.

### Behaviour

- **Upload:** refuses a duplicate name, as now; otherwise streams to the bucket.
- **Delete project:** removes the bucket objects first. If that fails, the deletion stops with an error and the project stays, so nothing is orphaned or lost.
- **Compose:** a `garage` service (pinned `dxflrs/garage:v2.6.0`, command `/garage server --single-node --default-bucket`, volumes for its data and metadata). Charter starts after Garage is healthy. A setup script writes `.env` and `garage.toml` with random secrets on first run; they are never committed. The healthcheck uses the Garage CLI, because the image has no shell or `curl`.
- **Copy on first run:** at startup, with S3 configured, Charter copies every local document the bucket does not already hold, then compares sizes. It is safe to run again. A failure (for example Garage not ready) is logged and retried at the next start, and the app still starts. `flask migrate-documents` runs it by hand and prints the report. Local files stay; the README says they can be deleted once you have looked at the result.

### Testing

Unit tests run against an in-memory fake with the same interface, covering the interface rules, the copy (including re-runs, a partial failure and a size mismatch), project deletion, and the settings checks. One integration test talks to a real Garage container and runs in CI's Docker job.

## Left to the builder

Template and wording changes on the Documents tab, the exact healthcheck command, log wording, and test layout.

## Calls I made (please check)

- boto3 as the client library.
- Key layout `<workspace>/<project-id>/<file name>`, with workspace `default` outside hosted mode, so existing documents copy under `default/`.
- The copy runs automatically at startup as well as on demand.
- Feature off unless all four settings are set; partial settings are an error.
- Local copies are never deleted by Charter.

## Related designs

Hosted mode (sign-in and a private workspace per person) is in `2026-12-14-hosted-mode-design.md` and builds on this one. Deploying to a VM is a third, later design.

## Affected by the hosting question

The separate research note on Code Engine and App ID (branch `research/code-engine-appid`) found that a Garage container does not fit Code Engine, which has no persistent disk for it. This design avoids that problem: the same code would talk to IBM Cloud Object Storage there, with only the settings changed.
