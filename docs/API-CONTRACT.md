# API Contract — DeployWatch (freeze before parallel work)

This contract covers the DeployWatch, investigation, and internal endpoints
of the new joint repository. The `engine/` module (repository import,
flowchart map, search, citation grounding) is internal in Phase 1; its
frontend-facing endpoints are defined during the engine-integration spike
and added to this contract in the spike PR itself, by joint agreement,
before the deployment chart depends on them. The investigation data shape below is frozen first, before parallel
work builds on it. After the freeze, changes to this contract require both
developers' approval.

Errors use a safe envelope: `{"error":{"code":"...","message":"..."}}`.
Write endpoints require header `X-Access-Key` (MVP single-workspace key).
Timestamps are ISO 8601 UTC. IDs are UUIDs.

## Projects
`POST /projects`
```json
// request
{"name":"Land Record Demo","github_url":"https://github.com/owner/repo",
 "production_url":"https://example.onrender.com"}
// 201 response
{"id":"uuid","name":"Land Record Demo","github_owner":"owner","github_repo":"repo",
 "repository_id":"uuid","production_url":"https://example.onrender.com",
 "imported_commit_sha":"abc123...|null",
 "created_at":"2026-12-30T00:00:00Z"}
```
`imported_commit_sha` records the exact snapshot held by the engine module,
so it can be re-imported if ephemeral hosting storage is wiped.

Project creation imports the repository **synchronously**: the response waits
for the import, which typically takes a few seconds and can take tens of
seconds for a large repository, so clients must allow a generous timeout and
show progress. If the import itself fails (repository unreachable, not
public, or download error), no project is created and the request fails
`422 {"error":{"code":"repository_import_failed",...}}`; the user can fix
the URL and retry. `imported_commit_sha` is `null` only when the snapshot
imported successfully but the exact commit SHA could not be resolved from
GitHub yet; in that state re-import falls back to the default branch and
investigation confidence is capped at `medium` until the SHA is known.

`GET /projects/{id}` → project plus
`{"health":{"state":"up|down|unknown","uptime_24h":99.2,"uptime_7d":98.7,
"latency_median_ms":380,"latency_p95_ms":640,"open_incidents":0},
"latest_deployment":{...}|null}`

Latency is reported as median and p95, never a raw average or line: free-tier
cold starts (30–60s) would wreck both. Cold-start checks are flagged and
excluded from the median/p95 band, and shown separately in the UI.

## Monitors
`POST /projects/{id}/monitors`
```json
{"name":"API health","url":"https://example.onrender.com/health",
 "expected_status":200,"keyword":"ok"}
```
`keyword` optional. Interval is fixed at 300s in MVP. URL must pass the SSRF guard
(public http/https only) or the request fails `422 {"error":{"code":"unsafe_url",...}}`.
Response: monitor object with `current_state`, `last_checked_at`,
`consecutive_failures`, `consecutive_successes`.

`GET /projects/{id}/monitors` → `{"monitors":[...]}`
`GET /monitors/{id}/checks?range=24h|7d` →
`{"checks":[{"checked_at":"...","ok":true,"status_code":200,"latency_ms":380,
"cold_start":false,"error_type":null,"deployment_id":null}]}` newest last,
gaps preserved (no fake points). The deployment chart renders these checks
as a median/p95 band with cold starts marked and gaps shown as gaps.

## Deployments
`POST /projects/{id}/deployments` (manual mark; triggers smoke checks)
```json
{"commit_sha":"abc123...","branch":"main","note":"optional"}
// 201
{"id":"uuid","commit_sha":"abc123...","previous_sha":"def456...|null",
 "source":"manual","deployed_at":"...","smoke_status":"pending|passed|failed"}
```
Smoke-check timing follows the rule decided before Phase 2 (a push webhook
does not mean the new deployment is live: delay + retry + health/version
signal). A `failed` smoke status is definite; it is the only definite red
on the deployment chart.

`GET /projects/{id}/deployments` → history newest first, each with `smoke_status`
and `smoke_checks:[{monitor_id,ok,status_code,latency_ms,prev_latency_ms}]`.
This list is also the deployment chart's data source: one timeline node per
deployment, incident markers from the incidents endpoint, latency band from
checks. Clicking a node highlights the deployment's changed files on the
flowchart map.

`POST /webhooks/github` — GitHub `push` and `deployment_status` events.
HMAC-SHA256 signature (`X-Hub-Signature-256`) verified over the raw body;
deduplicated on `X-GitHub-Delivery`; event stored before processing; responds
`202 {"received":true}`. Invalid signature → `401`.

## Incidents & investigation
`GET /projects/{id}/incidents` → open first:
```json
{"incidents":[{"id":"uuid","monitor_id":"uuid","opened_at":"...",
 "closed_at":null,"suspected_deployment_id":"uuid|null",
 "opening_check":{"checked_at":"...","status_code":500,"error_type":"http","latency_ms":120},
 "closing_check":null}]}
```
`opening_check.checked_at` is the failing check that opened the incident;
`closing_check` has the same shape (with its own `checked_at`) once the
incident closes, and is `null` while it is open. The deployment chart uses
these timestamps for incident markers.

`suspected_deployment_id` is suspicion, not blame: an incident that follows
a deployment is labelled "suspected" in the UI, because a third party can
also fall. The product must not accuse without evidence.

`POST /incidents/{id}/investigate` → runs correlation; `201` investigation:
```json
{"id":"uuid","incident_id":"uuid","suspected_deployment_id":"uuid|null",
 "compare_range":{"base_sha":"def456...|null","head_sha":"abc123...|null"},
 "confidence":"low|medium|high",
 "changed_files":["backend/app/api/routes.py"],
 "affected_modules":[{"path":"backend/app/main.py","reason":"imports changed file"}],
 "check_first":["backend/app/api/routes.py"],
 "explanation":"Hypothesis: ...",
 "citations":[{"path":"backend/app/api/routes.py","start_line":40,"end_line":58}],
 "llm_available":true,"created_at":"..."}
```
`suspected_deployment_id` repeats the incident's suspected deployment (or
`null` when none is suspected), and `compare_range` names the exact commits
the changed-file list was computed from (`base_sha` is the previous
deployment, `head_sha` the suspected one; either may be `null` when unknown,
in which case `changed_files` is empty and confidence is `low`).

With the LLM unavailable the same shape returns with `"llm_available":false`,
`explanation:null`, and deterministic evidence intact.
`GET /incidents/{id}/investigation` → latest investigation or `404`.

## Internal
`POST /internal/run-due-checks` — header `X-Cron-Secret`; idempotent; runs all due
monitors once; returns `{"checked":3,"opened_incidents":0,"closed_incidents":1}`.
Not part of the public API; never exposed in the UI. The GitHub Actions
checker cron stays manual-only until this endpoint ships in Phase 1, and
its schedule is enabled in the same PR that adds the endpoint.

## Engine (added in the engine-integration spike PR, by joint agreement)

The engine module's frontend-facing endpoints. Imported code is read as
data only and never executed. Snapshots are ephemeral on free-tier
hosting; a map/search request for a wiped snapshot re-imports it on
demand from the stored commit SHA before answering.

`POST /engine/import` (write endpoint, `X-Access-Key` when configured)

```json
// request
{"github_url":"https://github.com/owner/repo","ref":"main|null"}
// 201 response
{"repository_id":"uuid","github_owner":"owner","github_repo":"repo",
 "imported_commit_sha":"abc123...|null","file_count":42,"total_bytes":123456}
```

Import is synchronous and can take tens of seconds for a large
repository. The exact commit SHA is resolved through the GitHub API
first and that commit is downloaded, so `imported_commit_sha` names the
snapshot actually held; it is `null` only when SHA resolution failed
and the snapshot came from the requested ref (confidence capped at
`medium`, as above). Failures use the error envelope:
`422 repository_import_failed`, or `422 invalid_github_url` for a URL
that is not a public github.com repository root (optionally
`/tree/<branch>`).

`GET /engine/repositories/{repository_id}/map` →
`{"repository_id":"uuid","summary":{...},"structure":[...],
"nodes":[{"id":"...","label":"...","path":"...","group":"...",
"language":"...","kind":"frontend|backend|service|schema|test|config|external|other",
"description":"..."}],
"edges":[{"source":"...","target":"...","label":"...","kind":"import|api|schema|tests|deploy|external"}],
"groups":[{"id":"...","label":"...","kind":"..."}]}`

The flowchart dependency map: one node per file (aggregated past a
cap), edges from resolved imports and frontend API calls. The
deployment chart highlights a deployment's changed files on this map.
Unknown repository → `404 repository_not_found`.

`GET /engine/repositories/{repository_id}/search?q=...&context_lines=0` →
`{"repository_id":"uuid","query":"...","matches":[{"path":"...",
"line_number":40,"line":"..."}],"truncated":false}`

Deterministic line search over the snapshot; the evidence source for
investigation citations. `context_lines` (0–20) adds
`context_start_line`, `context_end_line`, and `context` to each match.
