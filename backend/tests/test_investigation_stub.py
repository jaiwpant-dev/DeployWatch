"""Investigation stub: honest 501, never fabricated evidence.

The real service replaces these handlers; until then the contract
paths answer ``investigation_not_available`` for a real incident and
the standard 404 envelope for an unknown one.
"""

from app.deploywatch.models import Incident, Monitor, Project


def _incident(db_session) -> Incident:
    project = Project(
        name="Demo",
        github_owner="owner",
        github_repo="repo",
        production_url="https://example.onrender.com",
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
    incident = Incident(
        monitor_id=monitor.id,
        opening_check={
            "checked_at": "2026-12-30T00:00:00Z",
            "status_code": 500,
            "error_type": "http",
            "latency_ms": 120,
        },
    )
    db_session.add(incident)
    db_session.commit()
    return incident


def test_get_investigation_is_honest_501(client, db_session):
    incident = _incident(db_session)
    response = client.get(f"/incidents/{incident.id}/investigation")
    assert response.status_code == 501
    body = response.json()
    assert body["error"]["code"] == "investigation_not_available"
    assert "being connected" in body["error"]["message"]


def test_post_investigate_is_honest_501(client, db_session):
    incident = _incident(db_session)
    response = client.post(f"/incidents/{incident.id}/investigate")
    assert response.status_code == 501
    assert response.json()["error"]["code"] == "investigation_not_available"


def test_unknown_incident_is_404_envelope(client):
    for method, path in [
        ("get", "/incidents/nope/investigation"),
        ("post", "/incidents/nope/investigate"),
    ]:
        response = getattr(client, method)(path)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"
