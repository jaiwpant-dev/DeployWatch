# Project Context — DeployWatch

Shared truth for both developers and both AI agents. Read this before touching code.

## Product

DeployWatch is a separate, dashboard-first product. When a deployment breaks
an endpoint, it shows which files and modules most likely caused it, with
evidence: failed check + deployment commit diff + affected modules from the
code map + citation-grounded explanation labelled as a hypothesis with
confidence. Target user: student, indie, and hackathon developers on
free-tier hosting.

The wedge is failure investigation. Monitoring and incidents are necessary
plumbing, but the investigation view — broken endpoint traced to the
deployment commit and affected modules with cited evidence — is the
differentiator and gets the most care.

## Shape (Option 2, locked by both developers on 2026-12-30)

- New joint repository, DeployWatch identity, dashboard-first UI.
- The CodeSense engine runs inside this repository as the `engine/` module
  of one modular monolith. Engine code is copied in once and owned here;
  there are no calls to the old CodeSense service.
- The original CodeSense repository and live deployment stay untouched.
- One deployable: React + Vite frontend, FastAPI backend, Supabase Postgres.

## The CodeSense engine (what moves into `engine/`)

CodeSense is Neeraj's existing live product: public GitHub repository import
(GitHub-link import only), a flowchart dependency map, Ask / Bug Detective /
Fix Review with search-based snippets and citation validation. Only the
engine parts move — repository import, flowchart map, search, citation
grounding. The old CodeSense UI does not move. Imported code is never
executed, and secret/dependency files are excluded from import.

Because hosting storage is ephemeral, the imported repository's commit SHA
is stored in the database; if the local copy disappears, that exact SHA is
re-imported.

## DeployWatch module

Projects, monitors, checks, incidents, deployments, smoke checks, and the
deployment chart. Checker triggered by external cron every 5 minutes
(free-tier web service sleeps); the cron schedule stays disabled until the
checker endpoint ships in Phase 1. See ARCHITECTURE.md and API-CONTRACT.md.

## Deployment chart rules

- One node per deployment on a timeline, with incident markers and latency
  on the same timeline. Clicking a deployment node highlights its changed
  files on the flowchart map; the map colours modules changed in the
  selected deployment as an overlay.
- Latency is a median/p95 band, never a raw line: cold starts (30–60s first
  check vs ~300ms normal) would wreck the scale. Cold-start checks are
  marked separately, and gaps where no check ran are shown as gaps.
- A red node is suspicion, not blame. A failed post-deployment smoke check
  is definite (red); an incident that merely follows a deployment is
  labelled "suspected". The product must not accuse without evidence.
- Build order: deployment timeline list with smoke status first, chart
  overlay on the same data second.

## MVP in / out

In: project = repository + production URL; HTTP monitors (status + keyword +
latency); incidents (2 consecutive failures open, 2 successes close); manual
+ webhook deployments; post-deploy smoke checks; deployment chart;
investigation screen; health dashboard; seeded-failure demo.
Out: auth/multi-user, private repositories, browser checks, status pages,
paging/alerts, embeddings, auto-fix, Redis/queues/microservices.

## Phases

- Phase 0: repository, branch protection, CI, docs, API contract freeze,
  Supabase. Exit: each developer merges one trivial PR through CI + review.
- Phase 1: DeployWatch core (projects, monitors, checker, incidents,
  dashboard) plus the engine-integration spike — engine code lands as a
  module, one repository imports, flowchart map renders. Proof only.
- Phase 2: deployments, webhook, smoke checks, deployment chart. The
  smoke-check timing rule (a push webhook does not mean the deployment is
  live: delay + retry + health/version signal) is decided before this phase.
- Phase 3: hero investigation.
- Phase 4: auth, private repositories, email alerts, always-on worker, launch.

## Ownership (locked by both developers on 2026-12-30)

- Neeraj Pandey: `engine/` + `investigation/`.
- hh: `deploywatch/` + dashboard.
- Shared: `core/`, API contract, dashboard shell, docs. Frozen-contract
  changes need both developers' approval; the investigation data contract is
  frozen first. Every shared PR has exactly one owner. Review rotates;
  ownership does not rotate mid-phase. Each AI agent works only in its own
  developer's branches.

## Rules

Branch → PR → review by the other developer → CI green → merge; no direct
pushes to `main`. A phase is done only when its exit test passes on the live
deployment. No fake buttons. Secrets in environment variables only, never in
chat or PRs. Public copy in professional English. Decisions logged in
DECISIONS.md. Honest progress, no silent failures.
