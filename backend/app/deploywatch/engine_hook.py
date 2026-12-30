"""Engine import hook — the seam between DeployWatch and the engine module.

Project creation must import the repository synchronously (API contract),
but repository import belongs to the engine module (Neeraj's Phase 1
spike). Until that lands, the null importer below lets project creation
proceed with a placeholder ``repository_id`` (generated locally) and
``imported_commit_sha = null``. That is a pre-spike placeholder state,
NOT the contract's unresolved-SHA state (which means a snapshot was
imported but its exact SHA could not be resolved, capping investigation
confidence at medium): here nothing has been imported at all, so project
creation must not be treated as live-done until the spike replaces this
importer. The spike replaces it with a
real importer that downloads the snapshot, resolves the exact commit SHA
via the GitHub API, and raises ``RepositoryImportError`` on failure so
the API can answer ``422 repository_import_failed`` with no project
created, exactly as the frozen contract requires.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class RepositoryImportError(Exception):
    pass


@dataclass(frozen=True)
class ImportResult:
    repository_id: str | None
    imported_commit_sha: str | None


class EngineImporter(Protocol):
    def import_repository(self, owner: str, repo: str) -> ImportResult:
        """Import owner/repo synchronously or raise RepositoryImportError."""
        ...


class NullEngineImporter:
    """Pre-spike placeholder: imports nothing. See module docstring — the
    null SHA here is not the contract's unresolved-SHA state."""

    def import_repository(self, owner: str, repo: str) -> ImportResult:
        return ImportResult(repository_id=None, imported_commit_sha=None)


engine_importer: EngineImporter = NullEngineImporter()
