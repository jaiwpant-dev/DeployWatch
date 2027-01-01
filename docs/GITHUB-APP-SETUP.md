# One-click GitHub connect — developer setup (one time, free)

Users should never copy a webhook secret. Instead they install the
DeployWatch **GitHub App** on the repositories they choose, and GitHub
delivers push / deployment_status webhooks for those repositories to
DeployWatch automatically. Creating the app is free; only a developer
does this once. Until these steps are done, the connect endpoints
fail closed with `503 github_app_not_configured` and the dashboard
says so honestly — manual website + public repo URL adding keeps
working.

## 1. Create the GitHub App

GitHub → your profile photo → **Settings** → **Developer settings** →
**GitHub Apps** → **New GitHub App**:

- **GitHub App name:** `DeployWatch` (if taken, e.g. `DeployWatch Monitor`;
  the URL slug GitHub generates is what `GITHUB_APP_SLUG` needs).
- **Homepage URL:** `https://deploy-watch-opal.vercel.app`
- **Callback URL:** leave blank (no user OAuth flow is used).
- **Setup URL:** `https://deploywatch-api-ylhq.onrender.com/github/setup`
- Tick **Redirect on update**.
- **Webhook:** tick **Active**.
  - **Webhook URL:** `https://deploywatch-api-ylhq.onrender.com/webhooks/github`
  - **Webhook secret:** the same value as `GITHUB_WEBHOOK_SECRET` in
    Render. Copy it from Render → `deploywatch-api` → Environment.
    Never paste it into chat, a PR, or the repo.
- **Repository permissions** (least privilege):
  - **Metadata:** Read-only (required by GitHub).
  - **Contents:** Read-only (repository snapshots / code maps).
  - **Deployments:** Read-only (deployment_status events).
  - Everything else: **No access**.
- **Subscribe to events:** tick **Push** and **Deployment status**.
- **Where can this GitHub App be installed?** **Any account**
  (so other users can install it on their own repositories).
- Create the app, then on its page:
  - Note the **App ID** and the app **slug** (from its public URL
    `https://github.com/apps/<slug>`).
  - **Generate a private key** — a `.pem` file downloads. Treat it
    like a password.

## 2. Set Render environment variables

Render → `deploywatch-api` → **Environment** → add:

| Name | Value |
|---|---|
| `GITHUB_APP_ID` | the numeric App ID |
| `GITHUB_APP_SLUG` | the slug from `github.com/apps/<slug>` |
| `GITHUB_APP_PRIVATE_KEY` | the full `.pem` contents (multi-line paste is fine; `\n`-escaped also works) |
| `DEPLOYWATCH_FRONTEND_URL` | `https://deploy-watch-opal.vercel.app` |

`GITHUB_WEBHOOK_SECRET` must already be set and must match the app's
webhook secret from step 1. Save — Render redeploys automatically.
Delete the downloaded `.pem` from your computer afterwards; Render is
its only home. Never send the key or the secret in chat.

## 3. Verify as a user

1. Open the dashboard → **My Websites** → sign in.
2. **Connect GitHub** → choose repositories → **Install**.
3. You land back on My Websites showing your GitHub login.
4. Pick a repository, enter its production URL, **Connect** — the
   project and monitor are created in one step.
5. Push a commit to that repository: a deployment should appear on
   the timeline and a smoke check should run, with no webhook ever
   configured by hand.

## Security notes

- The install redirect carries an HMAC-signed, expiring `state`
  binding the installation to the DeployWatch user who started it;
  the backend also verifies the installation belongs to this app.
- Installation access tokens are minted per request, never stored,
  and never sent to the browser.
- A repository can only be connected if it is in the user's own
  installation list; private repositories get monitoring + deployment
  webhooks, and code-map import is honestly reported as not done
  until authenticated snapshot import lands.
- Disconnecting in DeployWatch unlinks the installation locally;
  fully removing access is GitHub → Settings → Applications →
  DeployWatch → Uninstall.

> Note: the manual per-repository webhook setup remains available for
> the demo projects; one-click connect is for signed-in users.
