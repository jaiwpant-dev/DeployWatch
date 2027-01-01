# DeployWatch

**Deployment monitoring powered by the CodeSense engine, with
codebase-aware failure investigation in beta.**

DeployWatch helps you know whether your website is actually working
after a deployment — not just whether the build succeeded. It checks
live endpoints, records deployments and smoke-check verdicts, tracks
incidents, and lets you explore a connected repository's files and
dependencies in a code map.

DeployWatch is a separate, dashboard-first product. It reuses the
CodeSense code-understanding engine (repository import, flowchart map,
search, and citation grounding) as an internal module. The original
CodeSense product remains live and untouched.

Live demo: https://deploy-watch-opal.vercel.app

## Status — what works today

Honest status, verified on the live deployment. Anything not yet
proven live is labelled as such below.

**Working now**

- **User accounts and private workspaces.** Sign up / sign in, add
  and edit your own websites under **My Websites**, and see only your own
  projects. Signed-out visitors see a clearly labelled public demo
  workspace; user-owned projects, monitors, checks, incidents,
  deployments, timelines, and code maps are not publicly readable.
  Wrong-password attempts are rate-limited per account.
- **Repository connection and code maps.** Connect a public GitHub
  repository while adding a website or later from Code Maps. The
  owner-only code map shows files, folders, and dependency edges, with
  search returning real `path:line` matches. The public demo code map
  auto-refreshes to the latest commit. Private repositories are not
  supported yet, and no GitHub token is asked for or stored.
- **Scheduled monitoring.** HTTP checks with an SSRF guard (public
  http/https only, re-validated on every redirect) and a 75s timeout
  so sleeping free-tier sites can wake and pass as flagged cold
  starts. Incidents open after 2 consecutive failures and close after
  2 consecutive successes.
- **Email alerts.** When a monitored site goes down and an incident
  opens, the project owner receives an email alert. This was verified
  live with a real down website and a received down-alert email.
- **Deployment timeline and chart.** One node per deployment (green
  only on smoke pass, definite red only on smoke failure, "suspected"
  when an incident followed — suspicion, never blame), incident
  markers, changed files, recent commits, and a median/p95 latency
  band with cold starts marked separately and gaps preserved. Ranges:
  1 hour (5-minute points), 24 hours (15-minute points), 7 days, and
  30 days. The graph auto-refreshes while the page is open.
- **Mobile-friendly dashboard.** Calm, precise engineering-tool UI
  with real data only: overview, projects, code maps, deployments,
  issues, repository, search, and sign-in / My Websites.
- **Live deployment.** Dashboard on Vercel
  (https://deploy-watch-opal.vercel.app), backend on Render, and
  Supabase Postgres, with Alembic migrations and a go-live runbook
  ([docs/DEPLOYMENT.md](docs/DEPLOYMENT.md),
  [docs/GO-LIVE-CHECKLIST.md](docs/GO-LIVE-CHECKLIST.md)).
- **Checker trigger.** An external cron (Upstash QStash) calls the
  protected checker endpoint on a regular schedule, with the GitHub
  Actions schedule as a backup trigger, because free-tier services
  sleep and scheduled runs can be delayed or dropped. An occasional
  slot can still be missed, so the dashboard shows health as unknown
  when check data is stale instead of claiming a site is healthy. An
  exact every-5-minutes cadence is not guaranteed.

**Implemented, live verification still in progress**

- **Failure investigation (beta).** The investigation service is
  implemented on the frozen contract paths: changed files for the
  suspected deployment, affected modules with reasons, check-first
  order, `path:line` citations, confidence, and an optional
  citation-validated LLM hypothesis (without a configured LLM it
  honestly reports deterministic evidence only). It has not yet been
  proven end to end on a real live incident with a connected
  repository and deployment, so it is presented as beta — not as a
  tested headline feature. When no investigation is available, the
  UI says so honestly.
- **GitHub webhook deployments.** A signed GitHub webhook endpoint is
  implemented (push on the default branch, production
  `deployment_status` success), deduplicated per commit, with smoke
  checks on a delay-and-retry timing rule and durable smoke attempts.
  Unsigned/forged webhook requests are rejected. A final real-event
  live verification is still in progress, so treat the webhook flow
  as implemented rather than fully proven.
- Highlighting changed files on the CodeSense flowchart code map is
  not claimed until it is verified live.

**Not in the MVP**

- Private repositories, Slack alerts, auto-fix or pull-request
  generation, and multi-repository projects.

## Architecture

One modular monolith — no microservices.

| Piece | Choice |
| --- | --- |
| Frontend | React + Vite, dashboard-first (`frontend/`) |
| Backend | FastAPI, Python 3.12 (`backend/`) |
| Database | Supabase Postgres in production, SQLite locally |
| Schema | Alembic migrations in production; `create_all` locally |
| Checker trigger | External cron (Upstash QStash) calling a protected endpoint on a regular schedule, GitHub Actions schedule as backup; occasional missed slots are shown honestly as stale/unknown health |
| Hosting | Backend on Render (free tier), dashboard on Vercel |

Backend modules under `backend/app/`:

| Module | Responsibility |
| --- | --- |
| `deploywatch/` | Projects, monitors, checker, incidents, deployments, smoke checks, deployment timeline |
| `engine/` | CodeSense engine as a module: repository import, flowchart map, search, citation grounding |
| `investigation/` | Correlation of a failure to a deployment and affected modules, grounded explanation |
| `core/` | Configuration, database session, error envelope, access key, SSRF guard |

Detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ·
API contract: [docs/API-CONTRACT.md](docs/API-CONTRACT.md) ·
Decisions: [docs/DECISIONS.md](docs/DECISIONS.md) ·
Project context: [docs/PROJECT-CONTEXT.md](docs/PROJECT-CONTEXT.md)

## Local development

Prerequisites: Python 3.12 and Node.js 18+.

Backend (terminal 1):

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
uvicorn app.main:app --reload    # http://localhost:8000, GET /health
```

With no environment set, the API uses a local SQLite database
(`backend/deploywatch.db`) and write endpoints are open — local
development only. Environment variable names (never values) are in
[.env.example](.env.example).

Optional demo data — one clearly-labelled sample project with
monitors, check history, deployments, and an open incident, so the
dashboard and chart have something to render. Local SQLite only; the
script refuses any other database URL:

```bash
cd backend
python scripts/seed_demo.py            # add --reset to reseed
```

Frontend (terminal 2):

```bash
cd frontend
npm ci
npm run dev                      # http://localhost:5173
```

The dashboard talks to `http://localhost:8000` by default; set
`VITE_API_BASE_URL` (see `frontend/.env.example`) to point elsewhere.
Signed-out visitors see the public demo workspace; signed-in users
see and manage only their own websites and connected repositories.

Tests and lint:

```bash
cd backend
python -m pytest
ruff check .
cd ../frontend && npm run build
```

## Deployment

Production go-live is a runbook, not a leap:
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) covers Supabase, Render,
Vercel, the checker cron, and the GitHub webhook in order, with the
environment-variable table and a post-go-live smoke checklist.
[docs/GO-LIVE-CHECKLIST.md](docs/GO-LIVE-CHECKLIST.md) is the ordered
checklist with an owner for every step. Secrets live only in the
hosting dashboards — never in this repository.

## Repository structure

```text
backend/
  app/
    core/           config, database, errors, security, SSRF guard
    deploywatch/    projects, monitors, checker, incidents,
                    deployments, smoke checks, timeline
    engine/         CodeSense engine module
    investigation/  failure investigation, cited evidence, LLM hypothesis
  alembic/          production schema migrations
  scripts/          local helpers (demo seed)
  tests/            pytest suite
frontend/
  src/              dashboard, deployment chart, investigation panel
docs/               architecture, API contract, decisions,
                    deployment runbook, go-live checklist
render.yaml         Render Blueprint for the backend
.github/workflows/  CI and the checker cron trigger
```

## Team and ownership

- **Neeraj Pandey** ([@neerajpandey-codes](https://github.com/neerajpandey-codes)) —
  `engine/` and `investigation/`
- **Jai** ([@jaiwpant-dev](https://github.com/jaiwpant-dev)) —
  `deploywatch/` and the dashboard
- Shared: `core/`, the API contract, the dashboard shell, and
  documentation. Every shared pull request has exactly one owner.

## Contributing / working rules

- No direct pushes to `main`: branch, pull request, review by the
  other developer, green CI (backend + frontend), then merge. Branch
  protection enforces this, including for admins.
- Changes to the frozen API contract
  ([docs/API-CONTRACT.md](docs/API-CONTRACT.md)) require both
  developers' approval; additive endpoints are documented as such.
- A phase is done only when its exit test passes on the live
  deployment — "done" means verified live, not just merged.
- No fake buttons and no fabricated evidence: every control works
  against the real API, and unavailable features say so honestly.
- Secrets live in environment variables only — never in code, pull
  requests, or chat. See [.env.example](.env.example) for names.
- Every architectural decision gets a dated line in
  [docs/DECISIONS.md](docs/DECISIONS.md).
- Incident-to-deployment correlation is labelled **suspected**,
  never blamed without evidence; a failed post-deployment smoke
  check is the only definite red. Latency is shown as a median/p95
  band with cold starts marked separately, never as a raw line.
