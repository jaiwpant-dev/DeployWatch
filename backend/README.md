# DeployWatch Backend

FastAPI modular monolith. Phase 1 implements the DeployWatch core:
projects, monitors, the checker with its incident state machine,
deployments with smoke checks, the GitHub webhook, and the
internal checker trigger, following the frozen contract in
[../docs/API-CONTRACT.md](../docs/API-CONTRACT.md).

Module layout under `app/`:

- `deploywatch/` — projects, monitors, checker, checks, incidents,
  deployments model. The engine import seam is
  `deploywatch/engine_hook.py`: until the engine spike lands, project
  creation proceeds with a placeholder `repository_id` and
  `imported_commit_sha` null. That is a pre-spike placeholder state —
  nothing has been imported — not the contract's unresolved-SHA state
  (snapshot imported, exact SHA unknown), and project creation is not
  live-done until the spike's real importer replaces it.
- `engine/` — CodeSense engine module (repository import, map, search).
- `investigation/` — failure correlation and grounded explanation.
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
Tables are created with SQLAlchemy `create_all` in this MVP slice; a
migrations framework replaces that before the production schema evolves.

## Configuration

Names only; real values live in the hosting environment (see
[../.env.example](../.env.example)):

- `DATABASE_URL` — Supabase Postgres in production; SQLite locally.
- `DEPLOYWATCH_ACCESS_KEY` — when set, write endpoints require the
  `X-Access-Key` header. Unset means open writes (local dev only).
- `DEPLOYWATCH_CRON_SECRET` — required by `POST /internal/run-due-checks`
  (`X-Cron-Secret` header); the endpoint is disabled until it is set. The
  same value goes into GitHub Actions secrets for the checker cron.
- `GITHUB_WEBHOOK_SECRET` — HMAC secret for `POST /webhooks/github`;
  required on a deployed instance.
- `DEPLOYWATCH_SMOKE_INITIAL_DELAY_SECONDS` /
  `DEPLOYWATCH_SMOKE_RETRY_DELAY_SECONDS` / `DEPLOYWATCH_SMOKE_MAX_ATTEMPTS`
  — smoke timing rule (defaults 60 / 30 / 3).
- `DEPLOYWATCH_CORS_ORIGINS` — comma-separated dashboard origins.
- `DEPLOYWATCH_CHECK_TIMEOUT_SECONDS` — per-check HTTP timeout; default
  75. It must stay well above the 10s cold-start threshold so a sleeping
  free-tier site (30–60s wake) can still answer successfully and be
  flagged as a cold start instead of timing out into a false incident.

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
- Smoke runs as an in-process background task for the MVP: if the process
  restarts or sleeps during the delay, that smoke run is lost and the
  deployment remains `pending` until a later durable worker/sweep. Smoke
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
