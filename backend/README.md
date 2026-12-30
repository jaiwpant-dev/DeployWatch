# DeployWatch Backend

FastAPI modular monolith. Phase 1: the engine module (CodeSense engine —
repository import, flowchart dependency map, search, citation grounding)
is live behind `/engine/*` endpoints; DeployWatch core endpoints land in
their own slice. Product endpoints follow
[../docs/API-CONTRACT.md](../docs/API-CONTRACT.md).

Module packages under `app/`: `deploywatch`, `engine`, `investigation`,
`core`. The engine seam for the DeployWatch core is
`app.engine.GitHubEngineImporter`:
`import_repository(owner, repo) -> ImportResult`, raising
`RepositoryImportError` on failure.

## Run locally

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
uvicorn app.main:app --reload
```

## Engine configuration (environment names only)

- `ENGINE_STORAGE_DIR` — imported snapshot root
  (default `backend/data/imports/`, ephemeral on free-tier hosting;
  snapshots re-import on demand from the stored commit SHA).
- `GITHUB_TOKEN` — optional; raises GitHub API rate limits for commit
  SHA resolution and repository compare.
- `DEPLOYWATCH_ACCESS_KEY` — when set, write endpoints require the
  `X-Access-Key` header.
- `LLM_API_KEY`, `LLM_MODEL`, `LLM_BASE_URL`, `LLM_TIMEOUT_SECONDS` —
  investigation explanations (Phase 3); import, map, and search work
  without them.
- `CORS_ORIGINS` — comma-separated frontend origins
  (default `http://localhost:5173,http://127.0.0.1:5173`).

Real values live in the hosting environment, never in the repo.

## Test and lint

```bash
python -m pytest
ruff check .
```
