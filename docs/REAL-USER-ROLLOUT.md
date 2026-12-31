# Real-user rollout: email alerts + failure investigation

Exact developer steps to take DeployWatch from the current read-only
demo to the first real users with (a) email alerts on incident
open/close and (b) a production-verified failure investigation.

**Environment variable names only in this document.** Values are pasted
by a developer directly into the hosting dashboard (Render) or the
provider's own page — never into chat, a pull request, or this repo.

## Honest state before you start

| Piece | State | What is still missing |
| --- | --- | --- |
| Email alert code (`backend/app/deploywatch/alerts.py`) | Implemented: stdlib SMTP, TLS, transition-only, never breaks the checker | A project `owner_email` to send to, and SMTP env on the backend |
| Project owner email | **Not integrated yet** — the checker reads `getattr(project, "owner_email", None)`, so today every alert is a logged no-op (`project has no owner_email`) | Auth/models slice must add and populate `owner_email` (migration + write path) |
| SMTP sending from production | **Not configured, and blocked on the usual ports**: Render free web services cannot send outbound traffic on ports 25, 465, or 587 ([Render docs](https://render.com/docs/free), [outbound connections](https://render.com/docs/outbound-connections)) | A provider that offers SMTP on an unblocked port (commonly 2525 with STARTTLS), or a future HTTPS email-API slice, or a paid Render instance (not approved — nothing paid without a developer decision) |
| Investigation service | Wired on the frozen contract; deterministic evidence (changed files, affected modules, citations, confidence) works without an LLM | Production test with LLM env set (below); it has not run in production yet |
| LLM hypothesis | Optional, citation-validated; absent/invalid output honestly returns `llm_available: false`, `explanation: null` | `LLM_API_KEY` + `LLM_MODEL` on Render |
| CodeSense-AI webhook | **Not added** — the user has no admin on that repository | Neeraj adds it (step 5) |
| Setup for a new user | Manual, by the team, per project | One-click GitHub auto-setup does not exist; do not promise it |
| Dashboard | Read-only for visitors; writes/investigation need the single access key at the API level | Per-user accounts are a separate slice; do not claim multi-user auth until it ships and is verified live |

Claims that are **not** true yet and must not be made publicly:
"email alerts are live", "AI explains every failure", "works with
private repositories", "one-click setup", "real-time" (checks run on a
5-minute external cron and a slot can occasionally be missed; stale
data shows as unknown, not healthy). The suspected deployment is
suspicion from timing, never proven cause.

## Step 1 — Land the owner-email integration (gate for alerts)

Owner: whoever owns the auth/models slice. Alerts cannot email anyone
until this is merged, migrated, and deployed:

1. Add `owner_email` to the project (or resolve it from the owning
   user) with an Alembic migration; run `alembic upgrade head` against
   production **before** deploying code that selects the column.
2. Populate it for the team's existing projects through the approved
   write path (access-key API), using an inbox a developer actually
   reads. Do not put a real address in the repo, tests, or docs.
3. Verify on the live API that the project payload/row carries the
   field (check presence, do not paste the address into chat).

Until then, the only honest alert test result is the no-op log line.

## Step 2 — Configure SMTP on Render (names only)

Owner: hh (backend hosting). Pick a **free** SMTP provider that offers
submission on port **2525** (STARTTLS) — ports 465/587 are blocked on
Render free, so a provider that only offers those will time out in
production even though it works locally. Use the provider's SMTP
credentials / app password, never a main account password when the
provider offers a scoped credential.

Render dashboard → backend service → Environment → add:

| Name | Notes |
| --- | --- |
| `SMTP_HOST` | Provider SMTP host |
| `SMTP_PORT` | `2525` on Render free (provider permitting); `587` STARTTLS or `465` implicit TLS only where the host allows them |
| `SMTP_USERNAME` | Provider SMTP username |
| `SMTP_PASSWORD` | Provider SMTP password / app password (secret) |
| `SMTP_FROM` | Authorized sender address for that provider account |
| `SMTP_USE_TLS` | Optional; defaults to true. Leave unset/`true` for any public provider |
| `SMTP_TIMEOUT_SECONDS` | Optional; defaults to 10 (clamped 1–30) |

Then redeploy/restart the backend and confirm in the Render logs that
the service came up healthy (`GET /health`). Verify the variable
**names** are present in the dashboard; never copy values anywhere.
If no free provider with an unblocked SMTP port is acceptable, stop
here and record the decision: the honest alternatives are a future
HTTPS email-API slice (free tier, API key in env) or a paid instance —
both need a developer decision, not a silent upgrade.

Alert behaviour to expect: exactly one email when an incident opens
(2 consecutive failed checks) and one when it closes (2 consecutive
successful checks), to the project `owner_email`. No email per check,
none for smoke checks, none while an incident stays open. Log lines:
`email alert sent: incident <id> opened|closed`,
`email alert skipped: ... (reason)`, `email alert failed: ...`.
A failed/skipped alert never blocks or rolls back checking.

## Step 3 — Controlled failing-monitor test (alerts + incident)

Owner: either developer; announce start/finish on the shared progress
board so both screens see it. Use a throwaway monitor so real project
history is not polluted:

1. Note the current incident count and confirm no test incident is open.
2. With the access key (API level; the dashboard stays read-only),
   create a throwaway monitor on a test project whose `owner_email`
   is a developer inbox, pointing at a URL that reliably fails
   (for example a path on the team's own backend that returns 404,
   with `expected_status` 200 — do not point it at a third party).
3. Trigger two checker runs (wait for the 5-minute cron, or call
   `POST /internal/run-due-checks` with the `X-Cron-Secret` header
   from a developer machine; the secret value stays out of chat).
   After the first failure: no incident, no email. After the second:
   incident opens and exactly one "Incident opened" email arrives
   (check spam/promotions too). Confirm the Render log line
   `email alert sent: incident <id> opened`.
4. Run one more failing check: still open, **no** second email.
5. Fix the monitor URL to a healthy endpoint on the team's own
   backend, run two more checks: incident closes after the second
   success and exactly one "Incident closed" email arrives.
6. Record the result honestly: timestamps, incident id, both emails
   received or the exact skip/failure log line. A timeout on port
   587/465 means the Render free port block (step 2), not bad
   credentials — do not keep retrying credentials.

### Cleanup (same session, not "later")

1. Delete the throwaway monitor (access-key API) and confirm it is
   gone from the dashboard/API.
2. The test incident/checks remain as evidence unless the team agrees
   to remove them through an approved data-cleanup path; if removed,
   say so on the progress board. Never hand-edit production rows
   silently.
3. If the test project itself was throwaway, delete it too and verify
   the production project/monitor counts are back to the real set.
4. Post the outcome (pass, or the exact blocker) on the progress board.

## Step 4 — Investigation production test (LLM env)

Owner: Neeraj for engine/investigation env, hh for Render access if
needed. The deterministic investigation already runs without an LLM;
this step verifies the optional hypothesis in production:

1. Render dashboard → backend service → Environment → add (names only):
   `LLM_API_KEY`, `LLM_MODEL`, and `LLM_BASE_URL` only if the chosen
   provider needs a non-default base URL; `LLM_TIMEOUT_SECONDS`
   optional. Also confirm `GITHUB_TOKEN` is present if compare/import
   rate limits require it (public repositories work without it).
2. Redeploy/restart; confirm `GET /health` is ok. Engine settings are
   cached per process, so env changes need the restart to take effect.
3. Use a real incident with a suspected deployment that has a previous
   deployment to compare against (the controlled test in step 3 only
   qualifies if its project has that deployment history; otherwise use
   the next real incident — do not fabricate one in production data).
4. Call `POST /incidents/{id}/investigate` with the `X-Access-Key`
   header from a developer machine, then `GET
   /incidents/{id}/investigation`. Verify: changed files match the
   real compare range, citations are real `path:line` entries,
   confidence is honest (capped when evidence is incomplete), and —
   only if the LLM responded with citations from the evidence list —
   `llm_available: true` with a hypothesis that says "suspected",
   never blame. `llm_available: false` with deterministic evidence
   intact is an honest pass for the evidence path and a clear signal
   to check the LLM env/provider, not a reason to fake an explanation.
5. Cleanup: investigations are append-only evidence; leave the test
   row, or remove test data only through the agreed cleanup in step 3
   and record it. Post the result on the progress board.

## Step 5 — CodeSense-AI webhook (Neeraj)

Owner: Neeraj (admin on the CodeSense-AI repository; hh cannot do
this step). Same shape as the two webhooks already live:

1. CodeSense-AI repo → Settings → Webhooks → Add webhook.
2. Payload URL: the production backend's `/webhooks/github` path;
   content type `application/json`; secret: the existing
   `GITHUB_WEBHOOK_SECRET` value, copied by Neeraj directly from
   Render into GitHub (never through chat).
3. Events: **Pushes** and **Deployment statuses**.
4. Confirm Recent Deliveries shows the ping returning 2xx, then make
   the next real push/deployment and verify a deployment is recorded
   for the CodeSense project and its smoke status resolves
   (`pending` → `passed`/`failed`). A ping alone is not proof the
   deployment path works.
5. Post completion (or the exact error) on the progress board.

## Step 6 — First real users: the honest offer

Only after steps 1–5 pass live:

- Onboard manually, one project at a time: repository (public only),
  production URL, monitors, owner email, webhook — set up by the team.
  Say plainly that setup is manual for now.
- Tell users the real cadence: checks about every 5 minutes, an
  occasional missed slot, cold starts on free hosting flagged as such,
  alerts on open/close transitions only, investigation evidence with
  a suspected (not proven) deployment and an LLM hypothesis only when
  the provider returns citation-valid output.
- Keep the dashboard read-only and the access key with the team until
  per-user auth ships and is verified; do not hand the single access
  key to external users.
- Watch the first incidents end to end (check → incident → email →
  investigation → close email) and record every gap on the progress
  board before inviting more users.
