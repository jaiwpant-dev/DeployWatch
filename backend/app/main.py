"""DeployWatch API entry point.

Phase 0 scaffold: only a health endpoint exists. Product endpoints land in
Phase 1+ following docs/API-CONTRACT.md.
"""

from fastapi import FastAPI

app = FastAPI(title="DeployWatch API", version="0.0.0")


@app.get("/health")
def health() -> dict[str, str | int]:
    return {"status": "ok", "service": "deploywatch", "phase": 0}
