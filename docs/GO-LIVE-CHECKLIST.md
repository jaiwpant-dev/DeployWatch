# DeployWatch — Go-Live Checklist

The ordered path from "merged" to "live and verified". Work top to
bottom; each step is verifiable before the next. Detail for every
step is in [DEPLOYMENT.md](DEPLOYMENT.md) — this file is the
checklist, that file is the runbook.

**Owners:** `hh` = DeployWatch/dashboard side, `Neeraj` =
engine/investigation side, `either` = whoever is free (say so on the
progress board so it is not done twice).

**Secrets rule:** real values live only in the hosting dashboards
listed below. Never in this repository, never in chat, never in a
pull request. This checklist carries names and locations only.

## 0. Before starting

| # | Step | Owner |
| --- | --- | --- |
| 0.1 | All go-live slices merged to `main` through branch → PR → other-developer review → green CI. No direct pushes; branch protection stays on. | either |
| 0.2 | CI green on `main` (backend + frontend jobs) on the exact commit being deployed. | either |
| 0.3 | Decide the checker-cron question (see step 5): enable the schedule at go-live, or land the small contract amendment deferring enablement. Both developers agree; record the outcome in [DECISIONS.md](DECISIONS.md). | hh + Neeraj |

## 1. Database — Supabase Postgres

| # | Step | Owner |
| --- | --- | --- |
| 1.1 | Create the Supabase project (region close to the Render region). | hh |
| 1.2 | Copy the connection string from Project Settings → Database. It goes into Render as `DATABASE_URL` in step 2 — nowhere else. | hh |
| 1.3 | Run schema migrations from `backend/` with `DATABASE_URL` in the shell environment only: fresh database → `alembic upgrade head`; existing `create_all`-era database → verify `uq_deployment_project_sha`, then `alembic stamp 0001_initial && alembic upgrade head`. Take a Supabase backup before migrating an existing database. | hh |
| 1.4 | Confirm `alembic current` reports head (`0002_smoke_attempts` or later). | hh |

## 2. Backend — Render

| # | Step | Owner |
| --- | --- | --- |
| 2.1 | Render Dashboard → New → Blueprint → select this repository (`render.yaml` declares the service, health check `/health`, free plan). | hh |
| 2.2 | Fill the prompted environment variables in the Render dashboard: `DATABASE_URL` (from step 1), `DEPLOYWATCH_ACCESS_KEY`, `DEPLOYWATCH_CRON_SECRET`, `GITHUB_WEBHOOK_SECRET` (each a fresh long random value generated for production), `DEPLOYWATCH_CORS_ORIGINS` (temporary value; fixed in step 3). Optional: `ENGINE_STORAGE_DIR`, `GITHUB_TOKEN`, `LLM_API_KEY` — set only if the wired feature needs them. | hh |
| 2.3 | Deploy and verify `GET https://<service>.onrender.com/health` returns ok (allow one 30–60s cold start). | hh |
| 2.4 | Verify write protection: creating a project without `X-Access-Key` is rejected; with the key it succeeds. Never deploy with writes open. | either |

## 3. Dashboard — Vercel

| # | Step | Owner |
| --- | --- | --- |
| 3.1 | Vercel → Add New Project → import this repository, **Root Directory = `frontend`** (`frontend/vercel.json` declares build/output/SPA rewrite). | hh |
| 3.2 | Set `VITE_API_BASE_URL` in Vercel to the Render backend URL (no trailing slash). It is public by design and baked in at build time; changing it needs a redeploy. | hh |
| 3.3 | Deploy, note the production URL, then set `DEPLOYWATCH_CORS_ORIGINS` on Render to that exact origin (never `*`). Render redeploys on env change. | hh |
| 3.4 | Open the dashboard: it loads (allow a cold start), shows the honest empty state, no CORS errors in the console, and the access-key panel accepts the key for writes. | either |

## 4. First real project

| # | Step | Owner |
| --- | --- | --- |
| 4.1 | Create the first real project (GitHub repo + production URL) through the dashboard with the access key. Do **not** run the demo seed against production — `backend/scripts/seed_demo.py` is local-SQLite-only and refuses Postgres URLs by design. | either |
| 4.2 | Add at least one monitor on a real public URL. | either |
| 4.3 | Confirm repository import state is honest: imported commit SHA recorded, or the documented unresolved-SHA state — never a placeholder presented as imported. | Neeraj |

## 5. Checker cron — GitHub Actions

The workflow `.github/workflows/checker-cron.yml` exists with its
schedule commented out on purpose. The frozen API contract says the
schedule is enabled in the same PR that adds the endpoint; the
recorded decision defers enablement to the production deployment,
because a live schedule against an undeployed endpoint only produces
failing runs. **This disagreement is settled by the two developers,
not by this checklist** (step 0.3).

| # | Step | Owner |
| --- | --- | --- |
| 5.1 | Repository → Settings → Secrets and variables → Actions: add `DEPLOYWATCH_API_URL` (backend base URL) and `DEPLOYWATCH_CRON_SECRET` (same value as on Render). | hh |
| 5.2 | Prove it manually first: Actions → "DeployWatch checker trigger" → Run workflow. Green run = endpoint accepted the secret and ran due checks (including the durable smoke sweep). | hh |
| 5.3 | Confirm the monitor from step 4.2 now shows `last_checked_at` and a check result in the dashboard. | either |
| 5.4 | If step 0.3 decided "enable at go-live": uncomment the two schedule lines in `.github/workflows/checker-cron.yml` (`schedule: - cron: "*/5 * * * *"`) through the normal branch → PR → review → merge flow. If it decided "amend the contract": land that amendment PR instead and leave the schedule commented, with the new enablement trigger written down. | hh (PR), Neeraj (review) |
| 5.5 | After enabling, watch the first few scheduled runs: green, roughly every 5 minutes (GitHub cron can be delayed; the UI states checks are approximate). | either |

## 6. Deployment webhook — per monitored repository

| # | Step | Owner |
| --- | --- | --- |
| 6.1 | Monitored repo → Settings → Webhooks → Add webhook: payload URL `https://<service>.onrender.com/webhooks/github`, content type `application/json`, secret = `GITHUB_WEBHOOK_SECRET` value from Render, events **Pushes** and **Deployment statuses**. | either |
| 6.2 | Check Recent Deliveries: ping returns 2xx. An unsigned/badly-signed delivery is rejected (401) — that is the HMAC working. | either |
| 6.3 | Test push to the default branch records a deployment; smoke status moves `pending` → `passed`/`failed` (60s delay + retries; a restart during the delay is rescued by the sweep on the next checker run). | either |

## 7. Post-go-live smoke verification

Run the full smoke test checklist in
[DEPLOYMENT.md](DEPLOYMENT.md#smoke-test-checklist-after-go-live).
Minimum bar before calling go-live done:

| # | Step | Owner |
| --- | --- | --- |
| 7.1 | `/health` ok; dashboard loads from the Vercel URL with no CORS errors. | either |
| 7.2 | Throwaway monitor at a failing URL: two checker runs → incident opens with the suspected deployment labelled suspected; fix the URL, two successes → incident closes. | either |
| 7.3 | Deployment chart renders nodes and incident markers; green/red only from smoke verdicts. | either |
| 7.4 | Data survives a Render restart (projects/monitors/incidents still present — Postgres, not disk). | hh |
| 7.5 | Investigation panel state is honest: real evidence if the service is wired, otherwise the "being connected" state — never fabricated changed files or citations. | Neeraj |
| 7.6 | No secret values in the repo, logs, or dashboard bundle (`VITE_API_BASE_URL` is the only public-by-design value). | either |

## 8. Announce and record

| # | Step | Owner |
| --- | --- | --- |
| 8.1 | Post the go-live result (URLs, what was verified, known limitations) on the shared progress board so both screens show it the same day. | either |
| 8.2 | Record any go-live decisions (cron outcome, hosting choices, deviations from the runbook) as dated lines in [DECISIONS.md](DECISIONS.md). | either |
| 8.3 | Known limitations stay written down, not discovered later: free-tier cold starts, sequential checker (one run takes the sum of its checks), migrations run manually before schema-dependent deploys, single access key instead of user accounts. | either |

## Secrets — where each value lives

| Name | Lives in | Set by |
| --- | --- | --- |
| `DATABASE_URL` | Render env (value from Supabase dashboard) | hh |
| `DEPLOYWATCH_ACCESS_KEY` | Render env; entered in the dashboard panel by whoever writes | hh |
| `DEPLOYWATCH_CRON_SECRET` | Render env **and** GitHub Actions secrets (same value) | hh |
| `DEPLOYWATCH_API_URL` | GitHub Actions secrets (not secret, stored alongside) | hh |
| `GITHUB_WEBHOOK_SECRET` | Render env **and** each monitored repo's webhook settings (same value) | either |
| `DEPLOYWATCH_CORS_ORIGINS` | Render env (dashboard origin, not secret) | hh |
| `VITE_API_BASE_URL` | Vercel env (public by design) | hh |
| `GITHUB_TOKEN` / `LLM_API_KEY` | Render env, only if the wired feature needs them | Neeraj |
