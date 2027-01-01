# DeployWatch Backend

FastAPI modular monolith. Phase 1 implements the DeployWatch core
(projects, monitors, the checker with its incident state machine,
deployments with smoke checks, the GitHub webhook, the internal
checker trigger) and the CodeSense engine module (repository import,
flowchart dependency map, search, citation grounding) behind
`/engine/*` endpoints, following the frozen contract in
[../docs/API-CONTRACT.md](../docs/API-CONTRACT.md).

Module layout under `app/`:

- `deploywatch/` — projects, monitors, checker, checks, incidents,
  deployments model. The engine import seam is
  `deploywatch/engine_hook.py`: it re-exports the engine's single
  `RepositoryImportError`/`ImportResult` and defaults to the real
  `GitHubEngineImporter`, so project creation imports synchronously and
  a failed import answers `422 repository_import_failed` with no
  project created. `imported_commit_sha` is null only in the
  contract's unresolved-SHA state (snapshot imported, exact SHA
  unknown, confidence capped at medium). After an ephemeral-storage
  wipe, snapshots re-import on demand driven from the durable Project
  row (`ensure_project_snapshot`), not the storage-dir sidecar.
- `engine/` — CodeSense engine module (repository import, flowchart
  map, search, citation grounding). Endpoints: `POST /engine/import`,
  `GET /engine/repositories/{id}/map`,
  `GET /engine/repositories/{id}/search`. Imported code is read as
  data only and never executed.
- `investigation/` — failure correlation and grounded explanation:
  `POST /incidents/{id}/investigate` (201, persisted) and
  `GET /incidents/{id}/investigation` (latest or 404). Compare
  failures use the error envelope; no evidence is fabricated.
- `core/` — configuration, database session, error envelope, access key,
  SSRF guard.

## Run locally

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
uvicorn app.main:app --reload
```

With no environment set, the API uses a local SQLite database
(`deploywatch.db`) and write endpoints are open — local development only.
Tables are created with SQLAlchemy `create_all` locally (new tables
appear automatically). Production schema changes go through Alembic
migrations — see "Migrations" below and
[../docs/DEPLOYMENT.md](../docs/DEPLOYMENT.md).

Demo data for a local dashboard walkthrough (one clearly-labelled
sample project with monitors, check history, deployments, and an
open incident). Local SQLite only — the script refuses any
non-SQLite `DATABASE_URL`, so it cannot seed production:

```bash
python scripts/seed_demo.py            # add --reset to reseed
```

## Configuration

Names only; real values live in the hosting environment (see
[../.env.example](../.env.example)):

- `DATABASE_URL` — Supabase Postgres in production; SQLite locally.
- `DEPLOYWATCH_PUBLIC_ACCESS` — `true` opens write endpoints to
  everyone (public demo mode, no key panel in the dashboard).
  Default `false` keeps the access-key guard; flip it back to
  restore protection.
- `DEPLOYWATCH_ACCESS_KEY` — when set and public mode is off, write
  endpoints require the `X-Access-Key` header.
- `DEPLOYWATCH_AUTH_SECRET` — HS256 signing secret for user-account
  bearer tokens (at least 32 characters, env only). Auth endpoints
  fail closed with `503 auth_not_configured` until it is set, in
  public demo mode included; there is no code default.
- `DEPLOYWATCH_AUTH_TOKEN_TTL_SECONDS` — bearer-token lifetime
  (default 86400 = 24h).
- `DEPLOYWATCH_CRON_SECRET` — required by `POST /internal/run-due-checks`
  (`X-Cron-Secret` header); the endpoint is disabled until it is set. The
  same value goes into GitHub Actions secrets for the checker cron.
- `GITHUB_WEBHOOK_SECRET` — HMAC secret for `POST /webhooks/github`;
  required on a deployed instance.
- `DEPLOYWATCH_SMOKE_INITIAL_DELAY_SECONDS` /
  `DEPLOYWATCH_SMOKE_RETRY_DELAY_SECONDS` / `DEPLOYWATCH_SMOKE_MAX_ATTEMPTS`
  — smoke timing rule (defaults 60 / 30 / 3).
- `DEPLOYWATCH_CORS_ORIGINS` — comma-separated dashboard origins
  (honoured alongside the engine's `CORS_ORIGINS`).
- `ENGINE_STORAGE_DIR` — imported snapshot root
  (default `backend/data/imports/`, ephemeral on free-tier hosting;
  snapshots re-import on demand from the stored commit SHA).
- `GITHUB_TOKEN` — optional; raises GitHub API rate limits for commit
  SHA resolution and repository compare.
- `LLM_API_KEY`, `LLM_MODEL`, `LLM_BASE_URL`, `LLM_TIMEOUT_SECONDS` —
  investigation explanations (Phase 3); import, map, and search work
  without them.
- `CORS_ORIGINS` — comma-separated frontend origins for the engine page
  (default `http://localhost:5173,http://127.0.0.1:5173`).
- `DEPLOYWATCH_SMOKE_SWEEP_AFTER_SECONDS` /
  `DEPLOYWATCH_SMOKE_SWEEP_BATCH_SIZE` /
  `DEPLOYWATCH_SMOKE_CLAIM_STALE_SECONDS` — durable smoke sweep tuning
  (defaults 60 / 5 / 600).
- `DEPLOYWATCH_CHECK_TIMEOUT_SECONDS` — per-check HTTP timeout; default
  75. It must stay well above the 10s cold-start threshold so a sleeping
  free-tier site (30–60s wake) can still answer successfully and be
  flagged as a cold start instead of timing out into a false incident.

## User accounts and add-own-URL (Phase 1)

Email/password accounts live in this backend's own `users` table
(scrypt hashes only, stdlib; no new dependency or paid provider).
`POST /auth/register` and `POST /auth/login` return a bearer token;
`GET /auth/me` (alias `GET /me`) returns the current user.
`POST /me/projects` with `{name, url}` creates a URL-only project
(`owner_id` set; `github_owner`/`github_repo`/`repository_id` null)
plus its monitor in one transaction, after the same SSRF validation
monitor creation uses. Free accounts are capped at 3 projects, the
same URL cannot be added twice by one user, `GET /me/projects` lists
only the caller's projects, and `DELETE /me/projects/{id}` deletes
only the caller's own (demo/other users' projects answer 404).
Existing demo projects keep `owner_id` null: publicly readable and
managed only through the unchanged access-key admin paths. User
projects are private: public list/detail and subresource reads
(monitors, checks, incidents, deployments, timeline, investigation)
expose demo projects only and answer 404 for a user-owned project;
the owner sees it through `GET /me/projects` after login. Phase 1 limits: no email
verification or password reset yet, and tokens are stateless until
expiry (deleting the user row invalidates them immediately).
Schema: Alembic `0005_users_owner_url_projects` — run
`alembic upgrade head` before deploying this code.

## Checker behaviour

Monitors are checked every 300 seconds when due, triggered externally via
`POST /internal/run-due-checks` (idempotent: an immediate second call
checks nothing). Each check goes through the SSRF guard (public http/https
only, re-validated on redirects), with a 75s default timeout
(`DEPLOYWATCH_CHECK_TIMEOUT_SECONDS`) and 256 KB response cap. Incidents
open after 2 consecutive failures and close after 2 consecutive successes;
an incident's suspected deployment is the latest deployment within 24
hours before it opened — suspicion, never blame. A passing check taking
10s or longer is flagged as a cold start and excluded from the latency
median/p95 band; the timeout is deliberately far above that threshold so
sleeping free-tier sites can wake (30–60s) and pass as cold starts rather
than timing out.

Due checks run sequentially in the MVP (no concurrency), so one
`run-due-checks` call takes the sum of its checks: several sleeping
monitors waking in one run can make the call take minutes. That is
accepted for now and revisited before monitor counts grow.

The checker cron schedule (`.github/workflows/checker-cron.yml`) stays
manual-only in this slice. Enabling the schedule deliberately lands with
the production deployment slice, not with the PR that adds the endpoint,
because the endpoint is not deployed yet — a live schedule would only
produce failing runs against a URL that does not exist.

## Test and lint

```bash
python -m pytest
ruff check .
```

## Deployments, webhook, smoke checks (slice 2)

- `POST /projects/{id}/deployments` records a deployment manually
  (`commit_sha`, optional `branch`, `note`, `message`, `deployed_at`,
  `source` manual|webhook) and schedules smoke checks; the response is
  `201` with `smoke_status: "pending"`. Deployments deduplicate on
  project + `commit_sha`: re-recording the same SHA (or a push webhook
  plus a `deployment_status` success for one commit) returns the existing
  deployment (`200` for manual) and schedules no second smoke run.
  `previous_sha` is the previously *recorded* deployment's commit
  (creation order, never `deployed_at`, which can arrive out of order). `GET /projects/{id}/deployments` lists history
  newest first with smoke status and per-monitor smoke results
  (`prev_latency_ms` is the monitor's last latency before the smoke run).
  `GET /projects` lists projects with health for the dashboard.
- `POST /webhooks/github` verifies `X-Hub-Signature-256` (HMAC-SHA256 over
  the raw body) when `GITHUB_WEBHOOK_SECRET` is set — unsigned or badly
  signed deliveries get `401`. With no secret set (local development only)
  unsigned deliveries are accepted; a deployed instance must set it.
  Deliveries are stored in `webhook_events` before processing and
  deduplicated on `X-GitHub-Delivery`; the response is
  `202 {"received": true, ...}`. Push events create a deployment only for
  the repository's default branch; `deployment_status` only on production
  success. Other events are stored and acknowledged without a deployment.
- Smoke timing rule: wait `DEPLOYWATCH_SMOKE_INITIAL_DELAY_SECONDS`
  (default 60), run every monitor, retry failed attempts up to
  `DEPLOYWATCH_SMOKE_MAX_ATTEMPTS` (default 3) spaced
  `DEPLOYWATCH_SMOKE_RETRY_DELAY_SECONDS` (default 30) before declaring
  `failed`. A slow cold-start pass counts as a pass. With no monitors the
  deployment stays honestly `pending` — never a fake pass.
- Smoke starts as an in-process background task, but durably: each
  attempt is claimed as a `smoke_attempts` row (unique deployment +
  attempt number) before checking, and `POST /internal/run-due-checks`
  first sweeps deployments still `pending` past
  `DEPLOYWATCH_SMOKE_SWEEP_AFTER_SECONDS` (default 60, aligned with the
  initial delay), oldest first, up to
  `DEPLOYWATCH_SMOKE_SWEEP_BATCH_SIZE` (default 5) per run. A lost
  background task therefore only delays the verdict to the next cron
  run; the sweep resumes from the recorded attempt count, respects
  retry spacing from the last finished attempt, and reclaims claims
  older than `DEPLOYWATCH_SMOKE_CLAIM_STALE_SECONDS` (default 600) as
  abandoned without consuming the attempt budget. Claims make
  background/sweep double-runs impossible. Smoke
  checks are recorded against the deployment only: they do not open/close
  incidents, move consecutive counters, or touch monitor
  `current_state`/`last_checked_at` — a smoke failure must not show the
  dashboard "down" before the deployment is live. The regular checker
  governs monitor state.
- CORS origins for the dashboard come from `DEPLOYWATCH_CORS_ORIGINS`
  (comma-separated; default local Vite origins). Never `*`.

## Deployment timeline (chart data)

- `GET /projects/{id}/timeline?range=24h|7d` is an additive read for
  the deployment chart; it changes no frozen contract shape. It returns
  deployments in the window (smoke status, `previous_sha`,
  `compare_range`, `changed_files: null` until the engine wiring
  computes them — null means unknown, not empty), incidents overlapping
  the window with `suspected_deployment_id` and a `"suspected"` label,
  and latency buckets (24h → hourly, 7d → 6-hourly). Each bucket carries
  median/p95 over successful non-cold-start checker samples; cold starts
  are excluded and returned as `cold_start_marks`, smoke checks never
  enter the band, and buckets with no usable samples keep null
  median/p95 — gaps are preserved, never interpolated. A deployment an
  incident followed is flagged `suspected` with the incident ids:
  suspicion, never blame. Green is smoke pass only; definite red is
  smoke failure only.

## Migrations (Alembic)

Production schema is managed with Alembic (`alembic.ini`, `alembic/`);
`alembic` is pinned in `requirements.txt` because migrations run
where the backend deploys, not only in development. The database URL
comes from `DATABASE_URL` in the environment — never from the repo.

```bash
cd backend
DATABASE_URL=<connection string from the hosting env> alembic upgrade head
alembic current        # where the database stands
alembic revision --autogenerate -m "describe the change"   # new schema change
```

Revisions: `0001_initial` captures the pre-Alembic schema exactly as
`create_all` built it (including the `uq_deployment_project_sha`
unique constraint); `0002_smoke_attempts` adds the durable smoke
claim table; `0003_check_is_smoke` adds the explicit
`checks.is_smoke` marker (the regular checker stamps `deployment_id`
on ordinary checks, so it cannot identify smoke checks — migrate
before deploying code that selects the column, as `create_all` does
not add columns to existing tables). A database that already exists from the `create_all`
era is stamped, not rebuilt: verify the unique constraint exists,
then `alembic stamp 0001_initial && alembic upgrade head` (full
runbook in [../docs/DEPLOYMENT.md](../docs/DEPLOYMENT.md)). Local
development still boots with `create_all`; tests pin that migrated
and `create_all` schemas match.
