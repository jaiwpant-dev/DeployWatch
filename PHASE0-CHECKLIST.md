# Phase 0 Checklist — DeployWatch

Phase 0 sets up the connecting environment only: repository, access, CI,
documentation, and the frozen API contract. No product features ship in
Phase 0. The phase is done when the exit test at the bottom passes.

## Repository

- [ ] Repository `jaiwpant-dev/DeployWatch` created (public).
- [ ] Neeraj Pandey (`neerajpandey-codes`) invited as a collaborator with
      write access, and the invite accepted.
- [ ] Initial commit pushed: README, `docs/`, `.github/`, backend and
      frontend scaffolds, `.gitignore`, `.env.example`.
- [ ] Repository description and topics set (for example: deployment
      monitoring, failure investigation, FastAPI, React).

## Branch protection on `main`

Apply under Settings → Branches → Add branch protection rule (or a ruleset)
for `main`:

- [ ] Require a pull request before merging.
- [ ] Require at least 1 approving review (the other developer).
- [ ] Require status checks to pass before merging: the `backend` and
      `frontend` CI jobs.
- [ ] Require branches to be up to date before merging.
- [ ] Block force pushes and branch deletion.
- [ ] Do not allow bypassing the above settings (applies to administrators
      too, so neither developer can push directly to `main`).

Note: with two collaborators, the author of a pull request cannot approve
their own work, so review always comes from the other developer. That is the
intended flow.

## CI

- [ ] CI workflow (`.github/workflows/ci.yml`) runs on pull requests and on
      pushes to `main`: backend tests (`pytest`) and lint (`ruff`), frontend
      production build (`npm ci` + `npm run build`).
- [ ] Checker cron (`.github/workflows/checker-cron.yml`) stays manual-only
      (`workflow_dispatch`). The schedule is enabled only in the same pull
      request that adds the `POST /internal/run-due-checks` endpoint in
      Phase 1.

## Supabase

- [ ] Supabase project created for DeployWatch (separate from any existing
      project).
- [ ] Database connection string stored only in the hosting environment
      variables as `DATABASE_URL` — never in the repository, pull requests,
      or chat.
- [ ] No tables yet: schema lands with the Phase 1 pull requests that use it.

## Secrets (names only — values live in environment variables)

- [ ] `DATABASE_URL` / Supabase keys set in the hosting environment.
- [ ] `DEPLOYWATCH_CRON_SECRET` generated and set in both the hosting
      environment and GitHub Actions repository secrets (with
      `DEPLOYWATCH_API_URL`) — needed from Phase 1, harmless to prepare now.
- [ ] `GITHUB_WEBHOOK_SECRET` generated before Phase 2 webhook work.
- [ ] LLM API key set in the hosting environment before Phase 3.
- [ ] See `.env.example` for the full list of names. No secret values are
      committed anywhere.

## API contract freeze

- [ ] Both developers read `docs/API-CONTRACT.md`, including the
      investigation data shape, which is frozen first.
- [ ] Both developers record agreement in the initial pull request thread.
- [ ] After the freeze, contract changes require both developers' approval.

## Exit test

Phase 0 is done when all of the following are true:

- [ ] Each developer has merged one trivial pull request (for example, a
      documentation line) through the full path: branch → pull request →
      review by the other developer → green CI → merge.
- [ ] Branch protection is active on `main` and a direct push is rejected.
- [ ] CI is green on `main`.
- [ ] The API contract freeze is recorded.

Then Phase 1 starts in parallel: DeployWatch core (hh) and the
engine-integration spike (Neeraj), with hh reviewing the spike from the
start.
