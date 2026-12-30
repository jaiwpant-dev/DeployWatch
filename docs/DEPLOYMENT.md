# DeployWatch — Production Deployment Runbook

How to take DeployWatch live: Supabase Postgres, backend on Render
(free tier), dashboard on Vercel, checker triggered by GitHub Actions
cron, deployments recorded through a GitHub webhook.

**Secrets rule:** real values live only in the hosting dashboards
(Render, Vercel, GitHub Actions secrets, Supabase). Never in this
repository, never in chat. This document and `.env.example` carry names
only.

## Architecture at a glance

| Piece | Host | Config in repo |
| --- | --- | --- |
| Backend API (FastAPI) | Render web service, free plan | `render.yaml` |
| Dashboard (React + Vite) | Vercel | `frontend/vercel.json` |
| Database | Supabase Postgres | `DATABASE_URL` env var |
| Checker trigger | GitHub Actions cron, every 5 minutes | `.github/workflows/checker-cron.yml` |
| Deployment events | GitHub webhook on each monitored repo | `GITHUB_WEBHOOK_SECRET` env var |

The free-tier backend sleeps when idle. That is expected: the external
cron wakes it, checks tolerate a 30–60 second wake (75s timeout, cold
starts flagged and excluded from latency stats), and the dashboard's
first load after idle can take up to a minute.

## Environment variables

Canonical names. `DEPLOYWATCH_CORS_ORIGINS` is the one CORS name to use
everywhere; the backend still reads the legacy `CORS_ORIGINS` as a
fallback (canonical wins) so older setups keep working.

| Name | Where set | Required | Secret | Purpose |
| --- | --- | --- | --- | --- |
| `DATABASE_URL` | Render | Yes | Yes | Supabase Postgres connection string. Unset falls back to local SQLite (development only). |
| `DEPLOYWATCH_ACCESS_KEY` | Render | Yes (production) | Yes | Write endpoints require this in the `X-Access-Key` header. Unset means open writes — never deploy that way. (`ACCESS_KEY` is read as a fallback; do not use it.) |
| `DEPLOYWATCH_CRON_SECRET` | Render **and** GitHub Actions secrets | Yes | Yes | Shared secret for `POST /internal/run-due-checks` (`X-Cron-Secret` header). Endpoint is disabled (503) until set. Same value in both places. |
| `DEPLOYWATCH_API_URL` | GitHub Actions secrets | Yes (for cron) | No | Deployed backend base URL, e.g. `https://deploywatch-api.onrender.com` (no trailing slash). |
| `GITHUB_WEBHOOK_SECRET` | Render | Yes (deployed) | Yes | HMAC secret verifying `POST /webhooks/github`. Unsigned deliveries are rejected once set. |
| `DEPLOYWATCH_CORS_ORIGINS` | Render | Yes | No | Comma-separated dashboard origins, e.g. `https://deploywatch.vercel.app`. Explicit origins only, never `*`. |
| `VITE_API_BASE_URL` | Vercel | Yes | No | Backend base URL baked into the dashboard at build time. Changing it requires a redeploy. |
| `ENGINE_STORAGE_DIR` | Render | No | No | Engine snapshot directory (engine wiring). Free-tier disk is ephemeral; snapshots re-import from the stored commit SHA after a wipe. |
| `GITHUB_TOKEN` | Render | No | Yes | GitHub API token for repository import/compare (raises rate limits; public repos work without it). |
| `LLM_API_KEY` | Render | No | Yes | LLM provider key for investigation explanations (Phase 3). Product stays useful with it unset. |
| `DEPLOYWATCH_CHECK_TIMEOUT_SECONDS` | Render | No | No | Per-check timeout, default 75. Must stay well above the 10s cold-start threshold. |
| `DEPLOYWATCH_SMOKE_INITIAL_DELAY_SECONDS` / `DEPLOYWATCH_SMOKE_RETRY_DELAY_SECONDS` / `DEPLOYWATCH_SMOKE_MAX_ATTEMPTS` | Render | No | No | Smoke-check timing after a deployment (defaults 60 / 30 / 3). |
| `DEPLOYWATCH_SMOKE_SWEEP_AFTER_SECONDS` / `DEPLOYWATCH_SMOKE_SWEEP_BATCH_SIZE` / `DEPLOYWATCH_SMOKE_CLAIM_STALE_SECONDS` | Render | No | No | Durable smoke sweep tuning (defaults 60 / 5 / 600): pending age before the internal checker run rescues a deployment, batch bound per run, and when a claimed attempt is presumed abandoned. |
| `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` | — | No | Yes | Reserved for future Supabase API use; the MVP talks to Postgres directly via `DATABASE_URL`. Do not set unless a feature needs them. |
| `PORT` | Injected by Render | — | No | The start command binds `0.0.0.0:$PORT`. Do not set manually. |

## Deploy order

Do these in order; each step is verifiable before the next.

### 1. Supabase Postgres

1. Create a Supabase project (region close to the Render region).
2. Project Settings → Database → copy the **connection string** (URI).
   Use the pooled connection string if offered; keep the password in
   Supabase's dashboard and paste it only into Render in step 2.
3. Schema via Alembic (the app also runs `create_all` on boot, which
   only ever adds missing tables locally — production schema changes
   go through migrations, never manual `ALTER TABLE`):
   - **Fresh database:** run `alembic upgrade head` from `backend/`
     with `DATABASE_URL` set in the environment (the value lives in
     the shell/hosting env only, never in the repo). Revisions:
     `0001_initial` (projects, monitors, checks, deployments incl.
     the `uq_deployment_project_sha` unique constraint, incidents,
     webhook_events), then `0002_smoke_attempts` (durable smoke
     claim table), then `0003_check_is_smoke` (explicit
     `checks.is_smoke` marker; `deployment_id` is stamped on ordinary
     checks too and cannot identify smoke checks).
   - **Database that already exists from the `create_all` era:**
     first verify the `uq_deployment_project_sha` constraint exists
     on `deployments` (Supabase SQL editor:
     `SELECT conname FROM pg_constraint WHERE conname =
     'uq_deployment_project_sha';` — if it is missing, the database
     predates deployment dedup and needs that constraint added
     deliberately, after deduplicating rows, before stamping).
     Then `alembic stamp 0001_initial` and `alembic upgrade head`,
     which adds only `smoke_attempts` and the `checks.is_smoke`
     column and leaves data untouched. Migrate **before** deploying
     code that selects `is_smoke`: `create_all` does not add columns
     to existing tables, so unmigrated databases would error on
     check reads/writes.
   - Every later schema change ships as a new Alembic revision in
     the same PR as the model change; deploy order is migrate first,
     then deploy code that needs the new schema. Take a Supabase
     backup before migrating production.

### 2. Backend on Render

1. Render Dashboard → New → Blueprint → select this repository.
   `render.yaml` declares the service: `backend/` root, pip install,
   `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, health check
   `/health`, free plan.
2. Fill the prompted environment variables (the `sync: false` ones):
   `DATABASE_URL`, `DEPLOYWATCH_ACCESS_KEY` (generate a long random
   value), `DEPLOYWATCH_CRON_SECRET` (another long random value),
   `GITHUB_WEBHOOK_SECRET` (another), `DEPLOYWATCH_CORS_ORIGINS`
   (temporary value is fine; fix it in step 3 once the Vercel URL
   exists — e.g. `http://localhost:5173` until then).
3. Deploy. Verify `GET https://<service>.onrender.com/health` returns
   `{"status":"ok",...}`. First request may take up to a minute
   (cold start).

### 3. Dashboard on Vercel

1. Vercel → Add New Project → import this repository.
2. Set **Root Directory** to `frontend`. `frontend/vercel.json`
   already declares the Vite build, `dist` output, and the SPA
   rewrite; framework preset Vite is auto-detected.
3. Environment variable: `VITE_API_BASE_URL` =
   `https://<service>.onrender.com` (no trailing slash).
4. Deploy, note the production URL, then go back to Render and set
   `DEPLOYWATCH_CORS_ORIGINS` to that exact origin (add preview
   origins comma-separated only if needed). Render redeploys on env
   change.
5. Open the dashboard: it should load (allow a cold start), show the
   honest empty state, and accept the access key in its panel for
   write actions.

### 4. Checker cron (GitHub Actions)

The workflow `.github/workflows/checker-cron.yml` exists but its
schedule is **commented out on purpose**. Enabling it is a developer
decision, not a code detail: the frozen API contract says the schedule
is enabled in the same PR that adds the endpoint, while the recorded
decision defers enablement to the production deployment because a live
schedule against an undeployed endpoint only produces failing runs.
That disagreement is settled by the two developers (enable now, or a
small contract amendment deferring to this deployment slice) — this
runbook does not settle it.

Once decided and the backend is live:

1. Repository → Settings → Secrets and variables → Actions: add
   `DEPLOYWATCH_API_URL` and `DEPLOYWATCH_CRON_SECRET` (same value as
   on Render).
2. First prove it manually: Actions → "DeployWatch checker trigger"
   → Run workflow. A green run means the endpoint accepted the secret
   and ran due checks.
3. Enable the schedule — the exact change in
   `.github/workflows/checker-cron.yml` is uncommenting two lines:

   ```yaml
   on:
     schedule:
       - cron: "*/5 * * * *"
     workflow_dispatch:
   ```

   Land it through the normal branch → PR → review → merge flow.
   Note the curl `--max-time 120` in the workflow: due checks run
   sequentially, so several sleeping monitors can take minutes;
   revisit the cap if runs start timing out. GitHub cron can also be
   delayed several minutes — the UI states checks are approximate.

### 5. GitHub webhook per monitored repository

For each repository DeployWatch monitors (the repo whose deployments
should be recorded):

1. Repository → Settings → Webhooks → Add webhook.
2. Payload URL: `https://<service>.onrender.com/webhooks/github`
3. Content type: `application/json`.
4. Secret: the same value as `GITHUB_WEBHOOK_SECRET` on Render.
5. Events: **Pushes** and **Deployment statuses** (or "Send me
   everything" — unhandled events are stored and acknowledged).
6. Save, then check Recent Deliveries: the ping and the next push
   should return 2xx. A push to the default branch (or a production
   `deployment_status` success) records a deployment and starts smoke
   checks after the configured delay.

## Smoke test checklist after go-live

- [ ] `GET /health` returns ok (allow one cold start).
- [ ] Dashboard loads from the Vercel URL; no CORS errors in console.
- [ ] Creating a project without the access key is rejected; with the
      key (dashboard panel) it succeeds.
- [ ] A monitor on a real public URL gets checked: trigger the checker
      workflow manually once, then confirm `last_checked_at` and a
      check result appear.
- [ ] Point a throwaway monitor at a failing URL twice in a row
      (two checker runs) → incident opens; fix the URL, two successes
      → incident closes.
- [ ] Webhook ping delivery is 2xx; a test push records a deployment
      with smoke status moving from `pending` to `passed`/`failed`.
- [ ] Deployment chart renders nodes/incident markers; suspected
      labelling reads as suspicion, not blame.
- [ ] Data survives a Render restart (Manual Deploy → Restart):
      projects/monitors/incidents still present (Postgres, not disk).
- [ ] No secret values in the repo, logs, or dashboard bundle
      (`VITE_API_BASE_URL` is public by design; nothing else is).

## Cold-start expectations

- Render free tier sleeps after ~15 minutes idle; wake takes
  30–60 seconds. The first dashboard load or API call after idle is
  slow — that is the platform, not a bug.
- Monitored free-tier sites behave the same; the 75s check timeout
  lets them wake and pass, flagged as cold starts and excluded from
  the median/p95 latency band (shown as marks instead).
- Smoke checks start as an in-process background task, but the run
  is durable: every attempt is claimed in the `smoke_attempts` table
  before checking, and each internal checker run first sweeps
  deployments still `pending` past the sweep age (default 60s,
  bounded batch of 5, oldest first). A restart or sleep during the
  delay therefore delays the verdict to the next cron run instead of
  losing it; a claim older than 600s is presumed abandoned and
  reclaimed, and claims stop background/sweep double-runs. A
  deployment whose project has no monitors stays honestly `pending`
  until a monitor exists.
- The 5-minute cron keeps the backend mostly awake during the day;
  overnight gaps in the latency band are preserved as gaps, never
  interpolated.

## Rollback

- **Backend:** Render → service → Deploys → roll back to the previous
  successful deploy, or revert the offending commit on `main` through
  a PR (branch protection applies; no direct pushes).
- **Dashboard:** Vercel → Deployments → promote the previous
  deployment.
- **Database:** rolling back code does not drop tables or data;
  schema rollback is `alembic downgrade <revision>` and is a
  deliberate, backed-up operation (Database → Backups first), never
  part of an automatic rollback. Additive migrations are preferred
  so old code keeps working against the new schema.
- **Cron:** comment the two schedule lines back out (same PR flow) or
  disable the workflow in the Actions tab for an immediate stop.
- **Webhook:** disable it in the monitored repo's webhook settings;
  deployments can still be recorded manually via the API.

## Known limitations at go-live

- Single workspace, write access key only; no user auth (Phase 4).
- Public repositories only.
- Migrations are run manually (`alembic upgrade head`), not yet
  wired into the Render start command — migrate before deploying
  code that needs new schema (see step 1).
- Smoke verdicts after a restart wait for the next checker cron run
  (the sweep), so `pending` can last a few minutes on the free tier.
- Engine import/investigation features arrive with the engine wiring
  and Phase 3; until then project creation carries the documented
  placeholder import state.
