# DeployWatch Backend

FastAPI modular monolith. Phase 1 slice 1 implements the DeployWatch core:
projects, monitors, the checker with its incident state machine, and the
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
