# Documents in an S3 Bucket (Garage) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Store project documents in an S3-compatible bucket (Garage in Docker Compose), copy existing documents across, and keep local-disk storage when no bucket is configured.

**Architecture:** A new Flask-free `documents.py` defines one `DocumentStore` interface with `LocalDocuments` and `S3Documents` implementations plus a `migrate()` function. `create_app` picks the implementation from settings; the documents routes, the Documents tab and project deletion call the interface. Compose gains a `garage` service whose bucket and key are created by Garage itself.

**Tech Stack:** Python 3.12+, Flask, boto3, moto (tests only), Garage `dxflrs/garage:v2.6.0`, Docker Compose, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-14-document-storage-design.md`

## Global Constraints

- Garage must be v2.3.0 or later; pin the image `dxflrs/garage:v2.6.0` (checked: it creates layout, bucket and key with `/garage server --single-node --default-bucket` and `GARAGE_DEFAULT_ACCESS_KEY`, `GARAGE_DEFAULT_SECRET_KEY`, `GARAGE_DEFAULT_BUCKET`). The image has no shell: healthchecks and admin use `/garage ...`.
- Settings: `CHARTER_S3_ENDPOINT`, `CHARTER_S3_BUCKET`, `CHARTER_S3_ACCESS_KEY`, `CHARTER_S3_SECRET_KEY`, optional `CHARTER_S3_REGION` (default `garage`). On when endpoint, bucket and both keys are set; if only some are set, startup fails naming what is missing.
- Bucket key layout: `<workspace>/<project-id>/<file name>`; workspace is `default` outside hosted mode.
- `documents.py` imports no Flask. New root modules go in the `Dockerfile` COPY list and `.dockerignore` (guarded by `tests/test_packaging.py`).
- Pin versions verified on PyPI: `boto3==1.44.23`; dev: `moto[s3]==5.2.7`. Configure the client to send checksums only when required (`request_checksum_calculation='when_required'`, `response_checksum_validation='when_required'`) and use path-style addressing.
- The 25 MB upload limit and the duplicate-name refusal stay. Charter never deletes local document files.
- With no S3 settings, behaviour is exactly today's (local files); every existing test must pass unchanged.
- Run `ruff check .` and `python -m pytest -q` before every commit. Commit trailer: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

## Review Focus

- Only some S3 settings set (or blank values): startup refuses and names the missing variables. Pinned in Task 1.
- Bad document names (`../x`, `a/b`, a leading dot, backslashes, control characters, over-long): never reach a key or a path. Pinned in Task 2 and Task 3.
- Migration re-run after a partial failure or with Garage down at startup: the app still starts, a re-run finishes the job, nothing is duplicated or overwritten, and a same-name object of a different size is reported, not replaced. Pinned in Task 5.
- Project deletion when the bucket cannot be reached: the deletion stops, the project stays, nothing is lost. Pinned in Task 4.
- Downloads: an HTML document still arrives as an attachment with `nosniff`, whichever store serves it. Pinned in Task 4.

---

### Task 1: S3 settings

**Files:**
- Create: `documents.py`
- Modify: `errors.py`, `app.py` (`Settings`, `Settings.from_env`), `Dockerfile` (COPY list), `.dockerignore`
- Test: `tests/test_documents.py`

**Interfaces:**
- Produces: `errors.ConfigError(Exception)`: a startup configuration problem (not a web error).
- Produces: `documents.S3Settings` (frozen dataclass: `endpoint: str, bucket: str, access_key: str, secret_key: str, region: str = 'garage'`).
- Produces: `documents.s3_settings_from_env(env: Mapping[str, str]) -> S3Settings | None`; `None` when none of the four required variables is set; raises `ConfigError` naming every missing variable when only some are.
- Produces: `Settings.s3: S3Settings | None = None`, filled by `Settings.from_env()` from `os.environ`.

- [ ] **Step 1: Write the failing tests** in `tests/test_documents.py`: `test_no_s3_settings_means_off`, `test_four_settings_turn_s3_on_with_default_region`, `test_region_can_be_set`, `test_partial_settings_name_what_is_missing` (set only endpoint and bucket; the `ConfigError` message contains `CHARTER_S3_ACCESS_KEY` and `CHARTER_S3_SECRET_KEY` and not `CHARTER_S3_BUCKET`), `test_blank_values_count_as_missing`, `test_settings_from_env_reads_s3`, `test_settings_from_env_raises_config_error_on_partial`.
- [ ] **Step 2: Run** `python -m pytest tests/test_documents.py -q`. Expected: FAIL (import error).
- [ ] **Step 3: Implement** the three items above. Strip whitespace from values. Add `documents.py` to the `Dockerfile` COPY list and `.dockerignore` now, because `tests/test_packaging.py` fails for any top-level module that is not in both.
- [ ] **Step 4: Run** `python -m pytest tests/test_documents.py tests/test_packaging.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: read the S3 settings`.

### Task 2: The document store interface and local storage

**Files:**
- Modify: `documents.py`, `tests/fakes.py`
- Test: `tests/test_documents.py`

**Interfaces:**
- Produces: `documents.valid_name(name: str) -> bool`: false for empty, containing `/`, `\`, NUL or other control characters, starting with `.`, or longer than 255 bytes in UTF-8.
- Produces: the `DocumentStore` protocol (all methods take `workspace: str, project: str` first):
  - `list(workspace, project) -> list[str]`: sorted names, hidden names excluded.
  - `stat(workspace, project, name) -> int | None`: size in bytes, or `None` when absent or the name is invalid.
  - `put(workspace, project, name, fileobj) -> None`: raises `ValidationError` for an invalid name and `Conflict('A document already has this name. Rename the file and upload again.')` if it exists.
  - `open(workspace, project, name) -> tuple[Iterable[bytes], int]`: chunks and total size; raises `NotFound` for an invalid, hidden or missing name.
  - `delete_project(workspace, project) -> None`.
- Produces: `documents.LocalDocuments(data_dir: Path)`: documents live in `data_dir/<project>/docs/`, exactly as today (a lock around the write, a temp file, `os.replace`; symlinks and dot-files are never listed, opened or counted). `workspace` is ignored. `delete_project` does nothing, because deleting the project folder removes them.
- Produces: `tests.fakes.FakeDocuments`: an in-memory store with the same rules, a `fail_delete` flag that makes `delete_project` raise `StorageError`, and a `calls` list.

- [ ] **Step 1: Write failing tests**: for `valid_name` (parametrized good and bad names from the list above); for `LocalDocuments`: `test_put_then_list_stat_open_round_trip`, `test_duplicate_put_is_a_conflict_and_keeps_the_original`, `test_hidden_and_symlinked_files_are_invisible` (a symlink to a file outside the folder is not listed and `open` raises `NotFound`), `test_invalid_names_never_touch_the_disk`, `test_listing_is_sorted`, `test_delete_project_is_a_no_op_for_local_files`; and a small contract test class `StoreContract` run against both `LocalDocuments` and `FakeDocuments` (round trip, duplicate, invalid name, missing `open`).
- [ ] **Step 2: Run** `python -m pytest tests/test_documents.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `valid_name`, the protocol (a `typing.Protocol`), `LocalDocuments` and `FakeDocuments`. Reuse `storage.lock` and `atomic_write`'s temp-file pattern for the local `put`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat: a document store interface with local storage`.

### Task 3: S3 storage

**Files:**
- Modify: `documents.py`, `requirements.txt`, `requirements-dev.txt`
- Test: `tests/test_documents_s3.py`

**Interfaces:**
- Consumes: `S3Settings`, `DocumentStore`, `valid_name`.
- Produces: `documents.make_s3_client(settings: S3Settings)`: a boto3 S3 client with the endpoint, region, keys, path-style addressing, signature v4, checksums only when required, connect timeout 5 s and a read timeout of 60 s.
- Produces: `documents.S3Documents(client, bucket: str)` implementing `DocumentStore`. Key = `f'{workspace}/{project}/{name}'`. `list` pages through `list_objects_v2` on the prefix `f'{workspace}/{project}/'` and returns only direct children. `put` refuses duplicates under a `threading.Lock`, then uses `upload_fileobj`. `open` returns `(body.iter_chunks(65536), ContentLength)`. `delete_project` removes every object under the prefix in batches of 1000. Any `botocore` `BotoCoreError` or `ClientError` becomes `StorageError('The document store could not finish this operation. Please retry.')`; a missing key is `NotFound` / `None`.

- [ ] **Step 1: Add dependencies**: `boto3==1.44.23` to `requirements.txt`, `moto[s3]==5.2.7` to `requirements-dev.txt`; install into `.venv` (`uv pip install --python .venv/bin/python -r requirements-dev.txt`).
- [ ] **Step 2: Write failing tests** in `tests/test_documents_s3.py` using moto's `mock_aws` and a bucket created in a fixture: the same `StoreContract` as Task 2 against `S3Documents`; `test_keys_are_workspace_project_name` (inspect the bucket); `test_projects_with_a_shared_prefix_do_not_mix` (`proj` and `proj-2`); `test_delete_project_removes_every_object_in_batches` (1,005 objects, other project untouched); `test_client_sends_checksums_only_when_required` (assert on `client.meta.config`); `test_unreachable_store_is_a_storage_error` (client pointed at a closed local port with one retry); `test_large_upload_streams` (a 6 MB file round-trips).
- [ ] **Step 3: Run** them. Expected: FAIL.
- [ ] **Step 4: Implement** `make_s3_client` and `S3Documents`.
- [ ] **Step 5: Run** `python -m pytest tests/test_documents_s3.py tests/test_documents.py -q`. Expected: PASS.
- [ ] **Step 6: Commit** `feat: store documents in an S3 bucket`.

### Task 4: Use the store in the app

**Files:**
- Modify: `app.py`, `web/common.py`, `web/docs.py`, `web/projects.py`
- Test: `tests/test_documents_web.py`

**Interfaces:**
- Consumes: `DocumentStore`, `LocalDocuments`, `S3Documents`, `make_s3_client`, `FakeDocuments`.
- Produces: `create_app(settings=None, tracker=None, documents=None)`; the store is `documents`, else `S3Documents(make_s3_client(settings.s3), settings.s3.bucket)` when `settings.s3`, else `LocalDocuments(settings.data_dir)`. It is available as `app.extensions['charter'].documents`.
- Produces: `web.common.documents() -> DocumentStore` and `web.common.workspace_name() -> str` (returns `'default'`; the hosted-mode plan changes it).

- [ ] **Step 1: Write failing tests** in `tests/test_documents_web.py`, with `FakeDocuments` injected: `test_upload_goes_to_the_store_not_the_disk`, `test_duplicate_upload_is_409_with_the_existing_message`, `test_documents_tab_lists_from_the_store`, `test_download_streams_with_attachment_and_nosniff` (an `.html` document: `Content-Disposition` starts with `attachment`, `X-Content-Type-Options: nosniff`, body unchanged, `Content-Length` correct), `test_hidden_and_invalid_names_404`, `test_delete_removes_store_documents_then_the_project` (the fake's `calls` show the store was asked first), `test_delete_stops_when_the_store_fails` (`fail_delete=True`: the response is an error page, the project folder and its notes still exist, and the documents still list), `test_confirmation_page_counts_store_documents`, `test_default_is_local_files` (no S3 settings: the app's store is a `LocalDocuments`).
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement** the wiring. Upload still applies `secure_filename`, still rejects an empty name with the existing message, and streams `request.files['file'].stream` into `put`. Download answers with a streamed `Response` (mimetype from `mimetypes.guess_type`, falling back to `application/octet-stream`; `Content-Length`; `Content-Disposition: attachment` with a safe filename). The project deletion POST calls `documents().delete_project(workspace_name(), pid)` before `workspace.delete_project(path)`. On the confirmation page, replace `stats['documents']` with the store's count.
- [ ] **Step 4: Run** the full suite: `python -m pytest -q`. Expected: all pass, including `tests/test_packaging.py`, `tests/test_delete.py` and `tests/test_security_headers.py`.
- [ ] **Step 5: Commit** `feat: documents go through the store`.

### Task 5: Copy existing documents into the bucket

**Files:**
- Modify: `documents.py`, `app.py`
- Test: `tests/test_documents_migrate.py`

**Interfaces:**
- Consumes: two `DocumentStore`s.
- Produces: `documents.Report` (dataclass: `copied: int = 0`, `skipped: int = 0`, `failed: list[str]`; property `ok`; method `summary() -> str`, e.g. `Copied 3, already there 1, failed 0.`).
- Produces: `documents.migrate(source: DocumentStore, target: DocumentStore, projects: Iterable[tuple[str, str]]) -> Report` where `projects` yields `(workspace, project)`. For each document: if the target holds the same name with the same size it is skipped; if it holds a different size it is reported as failed and never overwritten; otherwise it is copied, then the target's size is compared with the source's and a mismatch is reported as failed. One failing document never stops the rest. Source files are never touched.
- Produces: `app.migrate_local_documents(settings, documents) -> Report | None` (returns `None` unless the store is an `S3Documents`), called once at the end of `create_app` inside a `try/except Exception` that only logs, and the Flask CLI command `flask migrate-documents`, which prints `Report.summary()` and each failure line and exits 1 when `not report.ok`.

- [ ] **Step 1: Write failing tests**: `test_copies_every_document_and_leaves_the_originals`, `test_second_run_copies_nothing` (`skipped` equals the first run's `copied`), `test_one_failure_does_not_stop_the_rest` (a target whose `put` raises for one name), `test_same_name_different_size_is_failed_not_overwritten`, `test_size_mismatch_after_copy_is_failed`, `test_startup_survives_an_unreachable_store` (an `S3Documents` pointed at a closed port: `create_app` returns and logs), `test_startup_copies_default_workspace_projects` (projects on disk, fake S3-type store), `test_cli_prints_summary_and_exit_code` (`app.test_cli_runner()`; exit code 1 with a failure, 0 without).
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement** `migrate`, `Report`, a helper that wraps source chunks as a readable file object, and the two app hooks. Projects come from `web.common.project_paths(settings.data_dir)` with workspace `'default'`.
- [ ] **Step 4: Run** `python -m pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit** `feat: copy existing documents into the bucket`.

### Task 6: Garage in Compose, setup script, CI and docs

**Files:**
- Create: `scripts/setup-compose.sh`, `tests/test_setup_script.py`, `tests/test_garage_integration.py`
- Modify: `compose.yaml`, `.gitignore`, `.github/workflows/ci.yml`, `README.md`, `docs/development.md`, `tests/test_packaging.py`

**Interfaces:**
- Produces: `scripts/setup-compose.sh`: idempotent; creates `.env` (keeps existing values) with `CHARTER_UID`, `CHARTER_GID`, `CHARTER_TZ` and `GARAGE_ACCESS_KEY` (`GK` plus 24 hex characters), `GARAGE_SECRET_KEY` (64 hex characters); and `garage.toml` (single node, SQLite, replication factor 1, `rpc_secret` and `admin_token` random, S3 on port 3900 with region `garage`) if missing. Both files get mode 600 and are git-ignored.
- Produces: the `garage` service in `compose.yaml`: image `dxflrs/garage:v2.6.0`, command `["/garage","server","--single-node","--default-bucket"]`, environment `GARAGE_DEFAULT_ACCESS_KEY`, `GARAGE_DEFAULT_SECRET_KEY`, `GARAGE_DEFAULT_BUCKET` (`charter-docs`), mounts for `garage.toml` and for its `meta` and `data` folders (default `./garage/`), a healthcheck `["CMD","/garage","status"]`, and no published ports. The `charter` service gets `CHARTER_S3_ENDPOINT: http://garage:3900`, the bucket and the two keys from `.env`, and `depends_on: garage: condition: service_healthy`.

- [ ] **Step 1: Write failing tests**: `tests/test_setup_script.py` (runs the script in a temp directory with `bash`): `test_creates_env_and_garage_config`, `test_key_shapes` (regexes), `test_second_run_keeps_every_value`, `test_files_are_private` (mode 600), `test_gitignore_lists_them`. `tests/test_packaging.py` additions: `test_garage_image_tag_matches_everywhere` (the `dxflrs/garage:v...` string is the same in `compose.yaml`, `.github/workflows/ci.yml` and `README.md`), `test_compose_wires_garage_to_charter` (text checks for the command, the healthcheck, `service_healthy` and the S3 variables), `test_boto3_is_pinned`.
- [ ] **Step 2: Write `tests/test_garage_integration.py`**, skipped unless `CHARTER_TEST_S3_ENDPOINT`, `_BUCKET`, `_ACCESS_KEY` and `_SECRET_KEY` are set: against that real server, round-trip a 1 KB and a 12 MB document (multipart), list, duplicate refusal, `delete_project`, and a full `migrate` from a `LocalDocuments`.
- [ ] **Step 3: Run** the new unit tests. Expected: FAIL for the script and packaging tests; the integration test is skipped.
- [ ] **Step 4: Implement** the script, `compose.yaml` and `.gitignore` changes. In `.github/workflows/ci.yml`, in the `test` job before the tests: write a `garage.toml`, start `dxflrs/garage:v2.6.0` with the three default variables, wait until `docker exec <name> /garage status` succeeds, and export the four `CHARTER_TEST_S3_*` variables through `$GITHUB_ENV`; stop it afterwards.
- [ ] **Step 5: Update the docs**: README quick start uses `./scripts/setup-compose.sh` instead of the hand-written `.env`; a section "Where documents are kept" (Garage in Compose, the settings table rows, copy-on-first-start and `flask migrate-documents`, local copies are never deleted by Charter, **back up the `garage/` folder**); `docs/development.md` (new module, the integration test and its variables).
- [ ] **Step 6: Verify end to end**: run `./scripts/setup-compose.sh` in a fresh temp clone, `docker compose up -d --build`, wait for healthy, create a project and upload a document through the app (check `docker exec` into the `charter` container, since Colima does not forward ports), restart the stack and confirm the document is still served, then `docker compose down`. Run `python -m pytest -q` (the integration test against a local Garage with the four variables set). Expected: all pass.
- [ ] **Step 7: Commit** `feat: Garage in Compose for document storage`.

## Self-review

- Spec coverage: settings and fail-closed partial config (Task 1), interface, local fallback and names (Task 2), S3 with checksum config (Task 3), routes, tab, delete order and fail-stop (Task 4), copy with verification, auto at startup and CLI, never deleting local files (Task 5), Garage service with healthcheck, generated secrets, backup note, CI integration test (Task 6).
- Names used across tasks: `DocumentStore` methods `list`, `stat`, `put`, `open`, `delete_project`; `S3Settings`; `make_s3_client`; `workspace_name()`; `documents()`; `Report`; `migrate`.
- Additions to the spec, made so the size checks and tests are possible: `stat` on the interface, moto as a dev dependency, and `ConfigError`. Record as rulings when executing.
