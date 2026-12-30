# DeployWatch Backend

FastAPI modular monolith. Phase 0 scaffold: a single `GET /health` endpoint
and the four module packages under `app/` (`deploywatch`, `engine`,
`investigation`, `core`). Product endpoints land in Phase 1+ following
[../docs/API-CONTRACT.md](../docs/API-CONTRACT.md).

## Run locally

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
uvicorn app.main:app --reload
```

## Test and lint

```bash
python -m pytest
ruff check .
```
