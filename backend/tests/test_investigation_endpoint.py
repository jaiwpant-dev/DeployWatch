"""Investigation endpoints: real service, persisted, honest fallback.

Network (GitHub compare), snapshot access, and the LLM are mocked at
the route seams; deterministic evidence and the frozen contract shape
are asserted exactly.
"""

import pytest

from app.deploywatch.models import Deployment, Incident, Monitor, Project
from app.investigation import routes as inv_routes
from app.investigation.compare import ChangedFile, CompareError, CompareResult
from app.investigation.explanation import generate_explanation
from app.investigation.service import CONTRACT_KEYS

CONTENTS = {
    "backend/app/api/routes.py": "from fastapi import APIRouter\nrouter = APIRouter()\n",
    "backend/app/main.py": "from backend.app.api.routes import router\napp = router\n",
}


def _setup(db_session, *, suspected=True, previous_sha="b" * 40):
    project = Project(
        name="Demo",
        github_owner="owner",
        github_repo="repo",
        production_url="https://example.onrender.com",
        imported_commit_sha="a" * 40,
    )
    db_session.add(project)
    db_session.flush()
    monitor = Monitor(
        project_id=project.id,
        name="API health",
        url="https://example.onrender.com/health",
    )
    db_session.add(monitor)
    db_session.flush()
    deployment = None
    if suspected:
        deployment = Deployment(
            project_id=project.id,
            commit_sha="a" * 40,
            previous_sha=previous_sha,
            branch="main",
        )
        db_session.add(deployment)
        db_session.flush()
    incident = Incident(
        monitor_id=monitor.id,
        suspected_deployment_id=deployment.id if deployment else None,
        opening_check={
            "checked_at": "2026-12-30T00:00:00Z",
            "status_code": 500,
            "error_type": "http",
            "latency_ms": 120,
        },
    )
    db_session.add(incident)
    db_session.commit()
    return project, deployment, incident


def _compare(owner, repo, base, head, token=None):
    assert (owner, repo) == ("owner", "repo")
    return CompareResult(
        base_sha=base,
        head_sha=head,
        status="ahead",
        files=(ChangedFile(path="backend/app/api/routes.py", status="modified"),),
    )


@pytest.fixture()
def mocked(monkeypatch):
    monkeypatch.setattr(inv_routes, "compare_fetcher", _compare)
    monkeypatch.setattr(
        inv_routes,
        "snapshot_loader",
        lambda project: (dict(CONTENTS), sorted(CONTENTS)),
    )

    async def no_llm(evidence):
        return None

    monkeypatch.setattr(inv_routes, "explanation_generator", no_llm)


def test_investigate_persists_and_get_returns_latest(client, db_session, mocked):
    _, deployment, incident = _setup(db_session)
    response = client.post(f"/incidents/{incident.id}/investigate")
    assert response.status_code == 201, response.text
    body = response.json()
    assert tuple(body) == CONTRACT_KEYS
    assert body["incident_id"] == incident.id
    assert body["suspected_deployment_id"] == deployment.id
    assert body["compare_range"] == {"base_sha": "b" * 40, "head_sha": "a" * 40}
    assert body["changed_files"] == ["backend/app/api/routes.py"]
    assert body["citations"]
    assert body["llm_available"] is False
    assert body["explanation"] is None
    assert body["confidence"] in {"medium", "high"}

    latest = client.get(f"/incidents/{incident.id}/investigation")
    assert latest.status_code == 200
    assert latest.json()["id"] == body["id"]


def test_get_before_any_run_is_404(client, db_session):
    _, _, incident = _setup(db_session)
    response = client.get(f"/incidents/{incident.id}/investigation")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "investigation_not_found"


def test_unknown_incident_is_404_envelope(client):
    for method, path in [
        ("get", "/incidents/nope/investigation"),
        ("post", "/incidents/nope/investigate"),
    ]:
        response = getattr(client, method)(path)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"


def test_no_suspected_deployment_is_low_and_empty(client, db_session, mocked):
    _, _, incident = _setup(db_session, suspected=False)
    response = client.post(f"/incidents/{incident.id}/investigate")
    assert response.status_code == 201
    body = response.json()
    assert body["confidence"] == "low"
    assert body["changed_files"] == []
    assert body["compare_range"] == {"base_sha": None, "head_sha": None}
    assert body["suspected_deployment_id"] is None


def test_compare_failure_uses_error_envelope(client, db_session, mocked, monkeypatch):
    _, _, incident = _setup(db_session)

    def failing(owner, repo, base, head, token=None):
        raise CompareError(status_code=429, code="compare_rate_limited")

    monkeypatch.setattr(inv_routes, "compare_fetcher", failing)
    response = client.post(f"/incidents/{incident.id}/investigate")
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "compare_rate_limited"
    # Nothing persisted on failure.
    assert client.get(f"/incidents/{incident.id}/investigation").status_code == 404


def test_llm_hypothesis_when_valid(client, db_session, mocked, monkeypatch):
    _, _, incident = _setup(db_session)

    async def fake_llm(evidence):
        return "Hypothesis: the route change may have broken the health check."

    monkeypatch.setattr(inv_routes, "explanation_generator", fake_llm)
    body = client.post(f"/incidents/{incident.id}/investigate").json()
    assert body["llm_available"] is True
    assert body["explanation"].startswith("Hypothesis:")


class _FakeLLM:
    def __init__(self, result):
        self.result = result

    async def generate_json(self, system, prompt, schema):
        return self.result


@pytest.mark.anyio
async def test_explanation_rejects_uncited_paths():
    evidence = {
        "changed_files": ["a.py"],
        "citations": [{"path": "a.py", "start_line": 1, "end_line": 2}],
    }
    bad = _FakeLLM({"explanation": "Hypothesis: x", "cited_paths": ["evil.py"]})
    assert await generate_explanation(evidence, llm=bad) is None
    good = _FakeLLM({"explanation": "Hypothesis: x", "cited_paths": ["a.py"]})
    assert await generate_explanation(evidence, llm=good) == "Hypothesis: x"
    assert await generate_explanation({"changed_files": [], "citations": []}) is None


@pytest.fixture()
def anyio_backend():
    return "asyncio"
