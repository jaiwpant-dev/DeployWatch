"""Owner-run investigation + owner deployment recording.

Pins the fix for "investigation always empty for real users": the
project owner can record a deployment of their own website and run
an investigation on their own incident with their bearer token,
while demo incidents stay access-key only and another user's
incident/project answers 404.
"""

import pytest

from app.core import security
from app.deploywatch.models import Deployment, Incident, Monitor, Project, User
from app.investigation import routes as inv_routes
from app.investigation.compare import ChangedFile, CompareResult

PASSWORD = "correct horse battery"


def _headers(client, email):
    response = client.post(
        "/auth/register", json={"email": email, "password": PASSWORD}
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _setup(db_session, owner_id=None):
    project = Project(
        name="Mine",
        owner_id=owner_id,
        github_owner="owner",
        github_repo="repo",
        production_url="https://example.onrender.com",
        imported_commit_sha="a" * 40,
    )
    db_session.add(project)
    db_session.flush()
    monitor = Monitor(
        project_id=project.id,
        name="Homepage",
        url="https://example.onrender.com",
    )
    db_session.add(monitor)
    db_session.flush()
    deployment = Deployment(
        project_id=project.id,
        commit_sha="a" * 40,
        previous_sha="b" * 40,
        branch="main",
    )
    db_session.add(deployment)
    db_session.flush()
    incident = Incident(
        monitor_id=monitor.id,
        suspected_deployment_id=deployment.id,
        opening_check={"status_code": 500, "error_type": "http"},
    )
    db_session.add(incident)
    db_session.commit()
    return project, deployment, incident


@pytest.fixture()
def mocked(monkeypatch):
    def compare(owner, repo, base, head, token=None):
        return CompareResult(
            base_sha=base,
            head_sha=head,
            status="ahead",
            files=(ChangedFile(path="backend/app/main.py", status="modified"),),
        )

    monkeypatch.setattr(inv_routes, "compare_fetcher", compare)
    monkeypatch.setattr(
        inv_routes,
        "snapshot_loader",
        lambda project: (
            {"backend/app/main.py": "app = None\n"},
            ["backend/app/main.py"],
        ),
    )

    async def no_llm(evidence):
        return None

    monkeypatch.setattr(inv_routes, "explanation_generator", no_llm)
    inv_routes._owner_runs.clear()


@pytest.fixture()
def access_key(monkeypatch):
    object.__setattr__(security.settings, "access_key", "s3cret")
    yield "s3cret"
    object.__setattr__(security.settings, "access_key", None)


def _owner_id(client, db_session, email="owner@example.com"):
    headers = _headers(client, email)
    user = db_session.query(User).filter_by(email=email).one()
    return headers, user.id


def test_owner_can_run_investigation_with_bearer_token(
    client, db_session, mocked, access_key
):
    headers, owner_id = _owner_id(client, db_session)
    _, deployment, incident = _setup(db_session, owner_id=owner_id)

    response = client.post(
        f"/incidents/{incident.id}/investigate", headers=headers
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["suspected_deployment_id"] == deployment.id
    assert body["compare_range"] == {"base_sha": "b" * 40, "head_sha": "a" * 40}
    assert body["changed_files"] == ["backend/app/main.py"]
    assert body["llm_available"] is False

    latest = client.get(
        f"/incidents/{incident.id}/investigation", headers=headers
    )
    assert latest.status_code == 200
    assert latest.json()["id"] == body["id"]


def test_other_user_and_anon_cannot_run_or_see_owner_investigation(
    client, db_session, mocked, access_key
):
    headers, owner_id = _owner_id(client, db_session)
    _, _, incident = _setup(db_session, owner_id=owner_id)
    assert (
        client.post(
            f"/incidents/{incident.id}/investigate", headers=headers
        ).status_code
        == 201
    )

    other = _headers(client, "other@example.com")
    for hdrs in (other, {}):
        run = client.post(f"/incidents/{incident.id}/investigate", headers=hdrs)
        assert run.status_code == 404, run.text
        read = client.get(f"/incidents/{incident.id}/investigation", headers=hdrs)
        assert read.status_code == 404, read.text


def test_demo_incident_still_requires_access_key(
    client, db_session, mocked, access_key
):
    headers, _ = _owner_id(client, db_session)
    _, _, incident = _setup(db_session, owner_id=None)

    # A signed-in user is not authorised for demo incidents.
    assert (
        client.post(
            f"/incidents/{incident.id}/investigate", headers=headers
        ).status_code
        == 401
    )
    assert client.post(f"/incidents/{incident.id}/investigate").status_code == 401
    ok = client.post(
        f"/incidents/{incident.id}/investigate",
        headers={"X-Access-Key": access_key},
    )
    assert ok.status_code == 201, ok.text


def test_owner_records_deployment_of_own_website(
    client, db_session, access_key
):
    headers, owner_id = _owner_id(client, db_session)
    project, _, _ = _setup(db_session, owner_id=owner_id)

    response = client.post(
        f"/me/projects/{project.id}/deployments",
        json={"commit_sha": "c" * 40, "branch": "main", "source": "webhook"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["commit_sha"] == "c" * 40
    assert body["previous_sha"] == "a" * 40
    # Provenance cannot be forged by the owner.
    assert body["source"] == "manual"

    again = client.post(
        f"/me/projects/{project.id}/deployments",
        json={"commit_sha": "c" * 40},
        headers=headers,
    )
    assert again.status_code == 200
    assert again.json()["id"] == body["id"]


def test_other_user_cannot_record_deployment(client, db_session, access_key):
    _, owner_id = _owner_id(client, db_session)
    project, _, _ = _setup(db_session, owner_id=owner_id)
    demo, _, _ = _setup(db_session, owner_id=None)
    other = _headers(client, "other@example.com")

    for pid in (project.id, demo.id):
        response = client.post(
            f"/me/projects/{pid}/deployments",
            json={"commit_sha": "d" * 40},
            headers=other,
        )
        assert response.status_code == 404, response.text
    assert (
        client.post(
            f"/me/projects/{project.id}/deployments",
            json={"commit_sha": "d" * 40},
        ).status_code
        == 401
    )
