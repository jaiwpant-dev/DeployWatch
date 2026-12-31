# DeployWatch

**Deployment monitoring with codebase-aware failure investigation —
powered by the CodeSense engine.**

When a deployment breaks your site, DeployWatch shows you which
deployment did it, which files changed, and which modules were
affected — with evidence. Uptime dashboards tell you a site is down;
codebase tools tell you how code is structured. DeployWatch connects
the two: a broken endpoint, traced back to the change that most likely
broke it.

A project in DeployWatch is one GitHub repository plus one deployed
URL. DeployWatch checks the deployed endpoints on a schedule, records
deployments (manually or from a GitHub webhook) with post-deployment
smoke checks, and when failures start it opens an incident linked to
the most recent deployment — labelled **suspected**, never blamed
without evidence. The investigation view then combines the failed
check, the deployment diff, affected modules, and a citation-grounded
explanation with a confidence level.

DeployWatch is a separate, dashboard-first product. It reuses the
CodeSense code-understanding engine (repository import, flowchart map,
search, and citation grounding) as an internal module. The original
CodeSense product remains live and untouched.

## Status — what works today

Honest status, no placeholders dressed up as features:

**Working now**

- Projects and monitors API with a dashboard-first React frontend
  (project health, monitors, incidents, deployments).
- Scheduled HTTP checking with an SSRF guard (public http/https only,
  re-validated on every redirect), a 75s timeout so sleeping
  free-tier sites can wake and pass as flagged cold starts, and an
  incident state machine (opens after 2 consecutive failures, closes
  after 2 consecutive successes).
- Deployments recorded manually or via a signed GitHub webhook
  (push on the default branch, production `deployment_status`
  success), deduplicated per commit, with smoke checks on a
  delay-and-retry timing rule. Smoke attempts are claimed durably, so
  a restart during the delay delays the verdict to the next checker
  run instead of losing it.
- Deployment chart: one node per deployment (green only on smoke
  pass, definite red only on smoke failure, "suspected" when an
  incident followed), incident markers, and a median/p95 latency band
  with cold starts marked separately and gaps preserved — never a
  raw latency line.
- Live deployment: dashboard on Vercel
  (https://deploy-watch-opal.vercel.app), backend on Render, and
  Supabase Postgres, with Alembic migrations and a go-live runbook
  ([docs/DEPLOYMENT.md](docs/DEPLOYMENT.md),
  [docs/GO-LIVE-CHECKLIST.md](docs/GO-LIVE-CHECKLIST.md)). The
  The checker is triggered every 5 minutes by an external cron
  (Upstash QStash) calling the protected endpoint, because GitHub
  Actions scheduled runs proved unreliable (delayed or dropped);
  the GitHub Actions schedule remains as a backup trigger. An
  occasional slot can still be missed, so the dashboard shows
  health as unknown when check data is stale instead of claiming
  a site is healthy.

**Investigation**

- The failure-investigation service is wired on the frozen contract
  paths: changed files for the suspected deployment, affected modules
  with reasons, check-first order, `path:line` citations, confidence,
  and an optional citation-validated LLM hypothesis (without a
  configured LLM it honestly reports deterministic evidence only).
  Results persist per incident; suspected is suspicion, never blame.
- Highlighting changed files on the CodeSense flowchart code map
  (the dashboard state seam is ready; it lights up with the engine
  wiring).

**Not in the MVP**

- User accounts / multi-user auth (the deployed dashboard is
  read-only for visitors; write, delete, and investigation
  endpoints still require a single access key at the API level,
  but there is no access-key panel in the frontend), private
  repositories, Slack alerts, auto-fix or pull-request generation,
  multi-repository projects. Email alerts on incident open/close are
  implemented (stdlib SMTP, transition-only) but not live yet: they
  need a project owner email and SMTP configuration — including an
  unblocked SMTP port on free hosting — per
  [docs/REAL-USER-ROLLOUT.md](docs/REAL-USER-ROLLOUT.md). Until then
  alerting is an honest logged no-op.

## Architecture

One modular monolith — no microservices.

| Piece | Choice |
| --- | --- |
| Frontend | React + Vite, dashboard-first (`frontend/`) |
| Backend | FastAPI, Python 3.12 (`backend/`) |
| Database | Supabase Postgres in production, SQLite locally |
| Schema | Alembic migrations in production; `create_all` locally |
| Checker trigger | External cron (Upstash QStash) calling a protected endpoint every 5 minutes, because free-tier web services sleep and GitHub Actions schedules can be delayed or dropped (kept as backup) |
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
The dashboard is read-only: it only calls public read endpoints.
Write endpoints exist at the API level and require the access key;
without it, the API rejects writes.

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
- **hh** ([@jaiwpant-dev](https://github.com/jaiwpant-dev)) —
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
