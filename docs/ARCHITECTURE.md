# Architecture — DeployWatch

Modular monolith: one repository, one FastAPI app, one React + Vite
frontend, one deployment. DeployWatch is a separate product with a
dashboard-first identity; the CodeSense engine lives inside it as a module.
The original CodeSense repository and deployment are untouched, and nothing
here calls the old CodeSense service.

Modules live under `backend/app/` and communicate through the contracts in
API-CONTRACT.md and shared core types.

## Modules

- `engine` (from CodeSense): repository import, flowchart dependency map,
  search, citation grounding. Knows nothing about monitors or incidents.
  The imported repository's commit SHA is stored in the database so the
  exact snapshot can be re-imported when ephemeral hosting storage is wiped.
- `deploywatch` (new): projects, monitors, checker, checks, incidents,
  deployments, smoke checks, deployment chart data. Never parses code,
  never calls the LLM.
- `investigation` (new, thin): incident → suspected deployment → changed
  files (GitHub compare) → affected modules (map + import neighbours) →
  grounded LLM explanation with validated citations and confidence. Every
  claim cites evidence; correlation is labelled "suspected", never blame.
- `core`: config, DB session, errors, security (SSRF guard, webhook HMAC,
  access key).

## Data (Supabase Postgres)

projects, monitors, checks (append-only evidence), deployments, incidents,
investigations, webhook_events (delivery_id unique). Incidents and
investigations reference checks; evidence is never overwritten. Projects
store the imported repository commit SHA for re-import.

## Checker

`run_due_checks()` is a plain function. MVP trigger: GitHub Actions cron
every 5 minutes → `POST /internal/run-due-checks` with a shared secret. The
cron schedule stays disabled (manual dispatch only) until the production
deployment slice: the endpoint existing in code is not enough, it must be
deployed and reachable, otherwise the schedule only produces failing runs.
Due checks run sequentially in the MVP, so a run's duration is the sum of
its checks (several sleeping monitors waking can take minutes).
Later: an always-on worker loop calling the same function. Checks record
actual timestamps; uptime is computed from checks that ran, and gaps are
shown as no-data, never silently counted as up or down.

## Deployment chart

One node per deployment on a timeline with incident markers and latency.
Clicking a node highlights the deployment's changed files on the flowchart
map (which requires that commit imported and mapped — the Phase 1 engine
spike is the prerequisite). Latency is rendered as a median/p95 band with
cold-start checks marked separately and no-data gaps preserved; a raw
latency line would be wrecked by 30–60s cold starts against ~300ms normal
checks. Smoke-check failure is definite red; an incident following a
deployment is labelled "suspected".

Smoke checks run after a deployment is recorded, following the timing
rule decided before Phase 2 (see DECISIONS.md): a push webhook does not
mean the new deployment is live yet, so smoke checks wait an initial
delay (default 60s), then run every monitor with bounded retries (3
attempts, 30s apart) before declaring a definite smoke failure. A slow
cold-start pass counts as a pass. In the MVP the smoke run is an
in-process background task; a restart or sleep during the delay can
leave a deployment smoke-pending, which a durable worker/sweep replaces
before launch. Smoke checks are evidence against the deployment and do
not drive the incident state machine.

## Security

- SSRF guard on every monitor URL and redirect: public IPs only, http/https
  only, 75s default timeout (`DEPLOYWATCH_CHECK_TIMEOUT_SECONDS`, kept well
  above the 10s cold-start threshold so sleeping sites can wake and pass),
  256 KB response cap, no stored credentials sent to targets.
- Webhooks: HMAC-SHA256 over the raw body, constant-time compare,
  store-then-process, deduplicate on delivery ID (GitHub does not
  auto-retry).
- Secrets in environment variables only. Imported code is never executed.
- LLM grounding: evidence-only prompt, citations validated, output labelled
  a hypothesis with confidence; deterministic evidence is returned even if
  the LLM is down.

## Failure modes

Cold-start timeouts are distinguished from HTTP errors; the 2-consecutive
rule governs incidents. GitHub API calls are token-authenticated and
compare results are cached per SHA pair. Checker gaps are never silently
counted as up or down.
