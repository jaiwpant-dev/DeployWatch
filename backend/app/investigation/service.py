"""Assemble an investigation in the frozen contract shape.

Deterministic core only (Phase 3 groundwork): compare the suspected
deployment against the previous one, map changed files onto the
engine flow graph, cite real snapshot lines, and grade confidence
honestly. The LLM explanation is Phase 3 proper, so for now every
result returns ``llm_available: false`` and ``explanation: null``
with the deterministic evidence intact, exactly as the contract
prescribes for the LLM-unavailable case. Nothing is faked.

``suspected_deployment_id`` is suspicion, never blame: this service
reports what changed and what it touches, not that the deployment
caused the incident.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from app.engine.repository_map import build_repository_map
from app.investigation.affected import affected_modules, check_first
from app.investigation.citations import (
    citations_from_snapshot,
    citations_from_snippets,
)
from app.investigation.compare import CompareResult, fetch_compare

# Exact keys of the frozen investigation shape (docs/API-CONTRACT.md).
CONTRACT_KEYS = (
    "id",
    "incident_id",
    "suspected_deployment_id",
    "compare_range",
    "confidence",
    "changed_files",
    "affected_modules",
    "check_first",
    "explanation",
    "citations",
    "llm_available",
    "created_at",
)


def _empty_result(
    *,
    incident_id: str,
    suspected_deployment_id: str | None,
    base_sha: str | None,
    head_sha: str | None,
    investigation_id: str | None,
    now: datetime | None,
) -> dict[str, Any]:
    return {
        "id": investigation_id or str(uuid.uuid4()),
        "incident_id": incident_id,
        "suspected_deployment_id": suspected_deployment_id,
        "compare_range": {"base_sha": base_sha, "head_sha": head_sha},
        "confidence": "low",
        "changed_files": [],
        "affected_modules": [],
        "check_first": [],
        "explanation": None,
        "citations": [],
        "llm_available": False,
        "created_at": (now or datetime.now(UTC)).isoformat().replace("+00:00", "Z"),
    }


def build_investigation(
    *,
    incident_id: str,
    suspected_deployment_id: str | None,
    base_sha: str | None,
    head_sha: str | None,
    owner: str,
    repo: str,
    imported_commit_sha: str | None = None,
    repository_id: str | None = None,
    snapshot_contents: Mapping[str, str] | None = None,
    file_paths: Iterable[str] | None = None,
    nodes: Iterable[Any] | None = None,
    edges: Iterable[Any] | None = None,
    snippets: Iterable[Any] | None = None,
    compare_fetcher: Callable[..., CompareResult] = fetch_compare,
    token: str | None = None,
    investigation_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build one investigation dict with exactly the contract keys.

    Inputs the wiring layer supplies once DeployWatch core merges:
    the incident and its suspected deployment, ``base_sha`` (previous
    deployment) and ``head_sha`` (suspected deployment), the project
    GitHub owner/repo, and the engine snapshot (contents, or a
    prebuilt graph's nodes/edges, and/or search snippets).

    Confidence rules, honestly graded:
    - ``low``: either SHA unknown (contract: empty changed files), or
      the compare shows no changed files.
    - ``medium``: changed files exist but evidence is incomplete —
      no affected-module mapping, no citations, a truncated compare
      file list, or ``imported_commit_sha`` is ``None`` (contract cap
      until the exact snapshot SHA is known).
    - ``high``: changed files + affected mapping + citations, with
      none of the caps above.

    Compare failures raise ``CompareError`` for the endpoint layer to
    surface in the error envelope; they are never disguised as a
    low-confidence result.
    """
    base = (base_sha or "").strip() or None
    head = (head_sha or "").strip() or None
    if base is None or head is None:
        return _empty_result(
            incident_id=incident_id,
            suspected_deployment_id=suspected_deployment_id,
            base_sha=base,
            head_sha=head,
            investigation_id=investigation_id,
            now=now,
        )

    compare = compare_fetcher(owner, repo, base, head, token=token)
    changed = list(compare.files)
    if not changed:
        return _empty_result(
            incident_id=incident_id,
            suspected_deployment_id=suspected_deployment_id,
            base_sha=base,
            head_sha=head,
            investigation_id=investigation_id,
            now=now,
        )

    graph_nodes = list(nodes) if nodes is not None else None
    graph_edges = list(edges) if edges is not None else None
    if graph_nodes is None and snapshot_contents:
        paths = (
            list(file_paths) if file_paths is not None else sorted(snapshot_contents)
        )
        repository_map = build_repository_map(
            repository_id or incident_id, paths, dict(snapshot_contents)
        )
        graph_nodes = list(repository_map.nodes)
        graph_edges = list(repository_map.edges)

    affected = (
        affected_modules(changed, graph_nodes, graph_edges or [])
        if graph_nodes is not None
        else []
    )
    changed_paths = [item.path for item in changed]
    evidence_paths = list(
        dict.fromkeys(changed_paths + [item.path for item in affected])
    )
    if snippets is not None:
        citations = citations_from_snippets(snippets, evidence_paths)
    elif snapshot_contents:
        citations = citations_from_snapshot(snapshot_contents, evidence_paths)
    else:
        citations = []

    capped = (
        not affected
        or not citations
        or compare.truncated
        or imported_commit_sha is None
    )
    confidence = "medium" if capped else "high"

    return {
        "id": investigation_id or str(uuid.uuid4()),
        "incident_id": incident_id,
        "suspected_deployment_id": suspected_deployment_id,
        "compare_range": {"base_sha": base, "head_sha": head},
        "confidence": confidence,
        "changed_files": changed_paths,
        "affected_modules": [item.as_dict() for item in affected],
        "check_first": check_first(changed, graph_nodes or [], graph_edges or []),
        "explanation": None,
        "citations": [item.as_dict() for item in citations],
        "llm_available": False,
        "created_at": (now or datetime.now(UTC)).isoformat().replace("+00:00", "Z"),
    }
