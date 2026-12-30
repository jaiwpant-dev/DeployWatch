"""Investigation endpoints — honest stub until the service lands.

The frozen contract (docs/API-CONTRACT.md) defines:
- ``POST /incidents/{id}/investigate`` -> 201 investigation
- ``GET /incidents/{id}/investigation`` -> latest investigation or 404

The investigation service itself is Neeraj's module (compare,
affected-module mapping, citations, confidence). Until it is wired
in, these routes exist so the dashboard can call the real contract
paths and show an honest "being connected" state instead of a
missing-route 404 that looks like "no investigation yet". They
return ``501 {"error": {"code": "investigation_not_available"}}``
for a real incident and the usual 404 envelope for an unknown one.
No investigation data is fabricated here.

When the service lands, replace the 501s with the real handlers;
the response shape is already frozen in the contract.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.errors import ApiError
from app.core.security import require_access_key
from app.deploywatch.models import Incident

router = APIRouter()
DbSession = Annotated[Session, Depends(get_db)]

_NOT_AVAILABLE = (
    "The investigation service is being connected. "
    "Deterministic evidence will appear here once it lands."
)


def _get_incident(db: Session, incident_id: str) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise ApiError(404, "not_found", "Incident not found.")
    return incident


@router.get("/incidents/{incident_id}/investigation")
def get_investigation(incident_id: str, db: DbSession) -> dict:
    _get_incident(db, incident_id)
    raise ApiError(501, "investigation_not_available", _NOT_AVAILABLE)


@router.post(
    "/incidents/{incident_id}/investigate",
    status_code=201,
    dependencies=[Depends(require_access_key)],
)
def investigate(incident_id: str, db: DbSession) -> dict:
    _get_incident(db, incident_id)
    raise ApiError(501, "investigation_not_available", _NOT_AVAILABLE)
