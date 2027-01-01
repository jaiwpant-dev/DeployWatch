# Decision Log

One dated line per decision. Newest first.

- 2026-12-30 — Deployment identity and ordering (junior-review fixes):
  deployments deduplicate on project + commit_sha (unique constraint), so
  a push webhook and a deployment_status success for one commit are one
  deployment, one timeline node, one smoke run; manual re-recording the
  same SHA returns the existing deployment. previous_sha chains by record
  creation order, never deployed_at (head-commit timestamps can invert
  the chain investigation compare_range depends on). Smoke checks record
  against the deployment only and never touch monitor
  current_state/last_checked_at/counters.

- 2026-12-30 — Smoke-check timing rule decided before Phase 2: a push
  webhook does not mean the new deployment is live, so smoke checks wait
  an initial delay (default 60s, `DEPLOYWATCH_SMOKE_INITIAL_DELAY_SECONDS`),
  then run every monitor; failed attempts retry up to 3 attempts total
  spaced 30s (`DEPLOYWATCH_SMOKE_RETRY_DELAY_SECONDS`,
  `DEPLOYWATCH_SMOKE_MAX_ATTEMPTS`) before smoke-failed is declared. A
  slow pass (cold start) counts as a pass. Smoke runs as an in-process
  background task in the MVP, so a restart/sleep during the delay can
  leave a deployment smoke-pending; a durable worker/sweep replaces this
  before launch. Smoke checks are recorded as evidence but do not drive
  incidents; the regular checker governs incidents. GitHub push webhooks
  create deployments only for the default branch, and deployment_status
  only on production success.

- 2026-12-30 — Checker timeout defaults to 75s
  (`DEPLOYWATCH_CHECK_TIMEOUT_SECONDS`), well above the 10s cold-start
  threshold: a sleeping free-tier site wakes in 30–60s, so a 10s timeout
  turned wakes into failures/false incidents and made `cold_start`
  unreachable. Due checks stay sequential in the MVP (run duration is the
  sum of its checks). The checker cron schedule is enabled with the
  production deployment slice, not the endpoint PR, because the endpoint
  is not deployed yet.

- 2026-12-30 — Repository arrangement locked by both developers: repository
  `DeployWatch` under hh's GitHub account (`jaiwpant-dev`) for hosting,
  Neeraj (`neerajpandey-codes`) as collaborator with write access from day
  one. Both developers are equal owners of the work.
- 2026-12-30 — Deployment chart locked: timeline node per deployment,
  incident markers, click-to-highlight changed files on the flowchart map.
  Latency as median/p95 band with cold starts marked and gaps preserved;
  smoke-check failure is definite red, an incident after a deployment is
  labelled "suspected", never blame.
- 2026-12-30 — Ownership locked by both developers: Neeraj takes the
  CodeSense/engine part (`engine/` + `investigation/`), hh takes
  DeployWatch (`deploywatch/` + dashboard). Shared: `core/`, API contract,
  dashboard shell, docs. The investigation data contract is frozen first;
  every shared PR has exactly one owner; hh reviews the engine spike from
  the start.
- 2026-12-30 — Phase 1 includes an engine-integration spike (engine code
  lands as a module, one repository imports, flowchart map renders; proof
  only). Leaving engine integration to Phase 3 was judged too risky, and
  the deployment chart's click-to-highlight depends on it.
- 2026-12-30 — Product shape locked by both developers (Option 2): new
  joint repository, separate dashboard-first DeployWatch product, CodeSense
  engine code as the `engine/` module inside one modular monolith, original
  CodeSense untouched. Not a feature tab inside the old product, and not a
  separate engine service.
- 2026-12-30 — Wedge locked: failure investigation linking a broken
  endpoint to the deployment commit and affected modules with cited
  evidence; not a generic uptime dashboard or codebase chatbot (both
  markets already served by larger tools). Surface is mostly DeployWatch,
  but investigation carries the value and gets disproportionate care.
- 2026-12-30 — Modular monolith; no microservices, Redis, or queues in MVP.
- 2026-12-30 — Supabase Postgres for persistence; monitors, checks, and
  incidents must survive restarts. Imported repository commit SHA is stored
  so the snapshot can be re-imported after ephemeral storage is wiped.
- 2026-12-30 — Checker triggered externally every 5 minutes (GitHub Actions
  cron) because the free-tier web service sleeps; checker logic written
  once as a function so an always-on worker can call it later unchanged.
  The cron schedule stays manual-only until the checker endpoint ships.
- 2026-12-30 — Incident opens after 2 consecutive failures, closes after 2
  successes; timeouts distinguished from HTTP errors (free-tier cold
  starts).
- 2026-12-30 — Investigation output is a labelled hypothesis with
  confidence; citations validated against supplied evidence; the product
  stays useful with the LLM off.
- 2026-12-30 — MVP has no auth (single workspace, write access key,
  read-only demo) and public repositories only; auth + GitHub App are
  Phase 4.
- 2026-12-30 — API contract frozen before parallel work; frozen-contract
  changes require both developers' approval.

- 2026-12-30 — Deployment chart data lands as one additive read,
  `GET /projects/{id}/timeline?range=24h|7d` (no frozen shape changed):
  deployment nodes, incident markers, median/p95 latency buckets
  (hourly for 24h, 6-hourly for 7d) with cold-start marks and null gap
  buckets. Smoke checks stay out of the latency band. `changed_files`
  is null (unknown) until engine wiring computes it; clicking a node
  selects the deployment now, flowchart highlight lands with that
  wiring.
- 2026-12-30 — Production deployment prep: backend on Render free tier
  via `render.yaml` (health check `/health`, secrets prompted in the
  dashboard, never in the repo), dashboard on Vercel
  (`frontend/vercel.json`, root directory `frontend`), Supabase
  Postgres via `DATABASE_URL`. Runbook: `docs/DEPLOYMENT.md`.
  `DEPLOYWATCH_CORS_ORIGINS` is the canonical CORS env name; legacy
  `CORS_ORIGINS` is read as a fallback only. Checker cron schedule
  stays commented out until the developers settle enable-now vs
  contract amendment; the runbook documents the exact two-line change.

- 2026-12-30 — Durable smoke sweep + migrations groundwork: smoke
  attempts are claimed in a new `smoke_attempts` table (unique
  deployment + attempt number) before checking, and the internal
  checker run sweeps deployments still `pending` past 60s (bounded
  batch of 5, oldest first, retry spacing respected, claims stale
  after 600s reclaimed as abandoned without consuming the attempt
  budget). A lost background task now delays the smoke verdict to
  the next cron run instead of losing it; the frozen
  `/internal/run-due-checks` response shape is unchanged. Schema
  moves to Alembic for production (`0001_initial` captures the
  `create_all`-era schema incl. `uq_deployment_project_sha`,
  `0002_smoke_attempts` adds the claim table; existing databases
  stamp `0001_initial` then upgrade). Local development still boots
  with `create_all`. Migrations are run manually for now, not wired
  into the Render start command.

- 2026-12-30 — Investigation UI shell (hh side) consumes the frozen
  contract shape exactly (`POST /incidents/{id}/investigate`,
  `GET /incidents/{id}/investigation`): suspected deployment labelled
  suspected, compare range, changed files, affected modules with
  reasons, check-first order, `path:start–end` citations, confidence
  badge, `llm_available: false` shows deterministic evidence only.
  Until Neeraj's investigation service is wired in, the backend
  answers an honest `501 investigation_not_available` (unknown
  incident still 404) so the dashboard shows "being connected"
  instead of fabricating evidence; a plain 404 from the real service
  means no investigation has run yet and offers the run action.
  Changed files feed `highlightedPaths` state in the dashboard, the
  seam FlowMap consumes at engine merge.

- 2026-12-30 — README/demo polish + go-live final check (hh side):
  root README rewritten to current honest status (working now vs
  investigation service being connected vs not in MVP), local
  quickstart, structure, contributing rules. Demo seed
  (`backend/scripts/seed_demo.py`) creates one clearly-labelled
  sample project/monitors/deployments/incident in local SQLite only
  and refuses non-SQLite `DATABASE_URL` so demo data can never land
  in production; idempotent without `--reset`.
  `docs/GO-LIVE-CHECKLIST.md` orders go-live steps with an owner
  (hh/Neeraj/either) per step, secrets locations, and the still-open
  checker-cron decision as an explicit developer item — the
  checklist does not settle it.

- 2026-12-30 — Explicit smoke marker (PR #5 review fix): timeline
  latency band filtered smoke checks via `deployment_id IS NULL`, but
  the regular checker stamps the latest deployment on ordinary checks,
  so the band emptied after the first deployment. Checks now carry
  `is_smoke` (Alembic `0003_check_is_smoke`, migrate before deploying
  the code); the band and smoke `prev_latency_ms` filter on it.
  `deployment_id` stamping is kept for deployment linkage. Historical
  smoke rows default to `is_smoke=false`.

- 2026-12-30 — Health summary excludes smoke checks: `project_health`
  uptime (24h/7d), latency median/p95, and derived state now count
  regular checker checks only (`is_smoke=false`), same rule as the
  timeline band. Smoke checks are deployment evidence; a failed smoke
  run no longer drags uptime down and a project with only smoke checks
  reads `unknown` with null uptime/latency. Response shape unchanged,
  so the frozen contract needs no amendment.

- 2026-12-30 — Investigation endpoint wired (Neeraj side): the honest
  501 stub is replaced by the real service on the frozen contract
  paths. Results persist in a new `investigations` table (Alembic
  `0004_investigations`, append-only; GET serves the latest, 404
  `investigation_not_found` before the first run). Compare range is
  previous deployment (stored `previous_sha` chain, creation-order
  fallback) to suspected deployment; snapshot/graph access is driven
  from the durable Project row via `ensure_project_snapshot`, and a
  snapshot that cannot be restored degrades to compare-only evidence
  with no mapping/citations claimed. The LLM hypothesis must cite
  only evidence paths; no key, provider failure, or invalid citation
  falls back to `llm_available: false` with deterministic evidence
  intact. Suspected remains suspicion, never blame.

- 2026-12-30 — Public access mode (hh decision): the deployed demo is
  open to everyone. `DEPLOYWATCH_PUBLIC_ACCESS=true` (set in
  render.yaml) makes write endpoints skip the access-key check and
  the dashboard's access-key panel is removed. Honest risk: anyone
  can create projects/monitors/deployments and run investigations in
  this mode. Reversible: set the env var to `false` and the existing
  `DEPLOYWATCH_ACCESS_KEY` guard applies again (default in code is
  `false`). Cron secret and webhook HMAC are unaffected.

- 2026-12-30 — Test-point bug fixes (standing bug-fix permission from
  hh): checker cron schedule enabled (`*/5 * * * *`, both developers
  approved at go-live; needs `DEPLOYWATCH_API_URL` +
  `DEPLOYWATCH_CRON_SECRET` repo secrets); one project per GitHub
  repository enforced case-insensitively (`409 duplicate_project`)
  with `DELETE /projects/{id}` auditable cascade for duplicate
  cleanup; dashboard never claims healthy/operational before a
  regular check has run ("Not checked yet"); Projects in the left
  menu; Code Maps auto-uses the selected project's repository.

- 2027-01-01: One-click GitHub connect uses a GitHub App installation
  (free), not per-repository webhooks or an OAuth token: users install
  the app on chosen repositories and push/deployment_status webhooks
  arrive at the existing signed endpoint automatically. Least-privilege
  read-only permissions; installation tokens are minted per request and
  never stored; endpoints fail closed until the app env vars are set
  (docs/GITHUB-APP-SETUP.md).
