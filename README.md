# DeployWatch

**When a deployment breaks your site, DeployWatch shows you which deployment
did it, which files changed, and which modules were affected — with evidence.**

DeployWatch monitors a deployed web application and, when an endpoint starts
failing, links the failure to the most recent deployment commit and the code
modules that deployment touched. The investigation view combines the failed
check, the deployment diff, affected modules highlighted on a flowchart code
map, and a citation-grounded explanation labelled as a hypothesis with a
confidence level. Uptime dashboards tell you a site is down; codebase tools
tell you how code is structured. DeployWatch connects the two: a broken
endpoint, traced back to the change that most likely broke it.

DeployWatch is a separate, dashboard-first product. It reuses the CodeSense
code-understanding engine (repository import, flowchart map, search, and
citation grounding) as an internal module. The original CodeSense product
remains live and untouched.

## Status

Phase 0 — repository, CI, documentation, and API contract setup. No monitoring
features are live yet. See [PHASE0-CHECKLIST.md](PHASE0-CHECKLIST.md) for the
setup steps and exit test, and [docs/PROJECT-CONTEXT.md](docs/PROJECT-CONTEXT.md)
for the shared project context.

## Stack

- Frontend: React + Vite (dashboard-first)
- Backend: FastAPI (Python 3.12), one modular monolith
- Database: Supabase Postgres
- Checker: external cron trigger (GitHub Actions) calling a protected endpoint,
  because free-tier web services sleep; the schedule stays disabled until the
  checker endpoint ships in Phase 1

## Module map

Backend modules live under `backend/app/`:

| Module | Responsibility |
| --- | --- |
| `deploywatch/` | Projects, monitors, checker, incidents, deployments, smoke checks |
| `engine/` | CodeSense engine as a module: repository import, flowchart map, search, citation grounding |
| `investigation/` | Correlation of a failure to a deployment and affected modules, grounded explanation |
| `core/` | Configuration, database session, security (SSRF guard, webhook HMAC) |

The frontend lives in `frontend/`. Architecture detail:
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). API contract:
[docs/API-CONTRACT.md](docs/API-CONTRACT.md). Decisions:
[docs/DECISIONS.md](docs/DECISIONS.md).

## Team and ownership

- **Neeraj Pandey** ([@neerajpandey-codes](https://github.com/neerajpandey-codes)) —
  `engine/` and `investigation/`
- **hh** ([@jaiwpant-dev](https://github.com/jaiwpant-dev)) —
  `deploywatch/` and the dashboard
- Shared: `core/`, the API contract, the dashboard shell, and documentation.
  Changes to the frozen API contract require both developers' approval. The
  investigation data contract is frozen first, before parallel work depends
  on it. Every shared pull request has exactly one owner.

## Working rules

- No direct pushes to `main`: branch, pull request, review by the other
  developer, green CI, then merge.
- A phase is done only when its exit test passes on the live deployment.
- No fake buttons: everything in the UI works.
- Secrets live in environment variables only — never in code, pull requests,
  or chat. See [.env.example](.env.example) for the variable names.
- Every architectural decision gets a dated line in
  [docs/DECISIONS.md](docs/DECISIONS.md).
- Incident-to-deployment correlation is labelled **suspected**, never blamed
  without evidence; a failed post-deployment smoke check is the only definite
  red. Latency is shown as a median/p95 band with cold starts marked
  separately, never as a raw line.
