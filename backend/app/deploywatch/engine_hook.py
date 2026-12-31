"""Engine import hook — the seam between DeployWatch and the engine module.

Project creation imports the repository synchronously (API contract).
The real importer is the engine module's ``GitHubEngineImporter``: it
resolves the exact commit SHA via the GitHub API, downloads that commit,
stores the snapshot, and raises ``RepositoryImportError`` on failure so
the API can answer ``422 repository_import_failed`` with no project
created, exactly as the frozen contract requires.

There is exactly one ``RepositoryImportError`` and one ``ImportResult``
in the codebase — the engine's — re-exported here so DeployWatch routes
and the engine can never drift into catching a different class than the
one raised. ``imported_commit_sha`` is null only in the contract's
unresolved-SHA state (snapshot imported, exact SHA unknown, confidence
capped at medium); there is no placeholder importer any more.
"""

from __future__ import annotations

from typing import Protocol

from app.engine.errors import RepositoryImportError
from app.engine.importer import GitHubEngineImporter, ImportResult

__all__ = [
    "EngineImporter",
    "ImportResult",
    "RepositoryImportError",
    "engine_importer",
    "ensure_project_snapshot",
]


class EngineImporter(Protocol):
    def import_repository(self, owner: str, repo: str) -> ImportResult:
        """Import owner/repo synchronously or raise RepositoryImportError."""
        ...

    def ensure_snapshot(
        self,
        owner: str,
        repo: str,
        imported_commit_sha: str | None,
        repository_id: str | None = None,
    ) -> ImportResult:
        """Re-import on demand after ephemeral storage is wiped."""
        ...


engine_importer: EngineImporter = GitHubEngineImporter()


def ensure_project_snapshot(project) -> ImportResult:
    """Restore a project's snapshot from its durable Project row.

    The Project row (Postgres) survives ephemeral-storage wipes that
    take both the snapshot and its metadata sidecar, so re-import is
    driven from ``github_owner`` / ``github_repo`` /
    ``imported_commit_sha`` / ``repository_id`` stored on the row.
    URL-only projects (null GitHub fields) have no snapshot to
    restore; that is an honest import failure, not a crash.
    """
    if not project.github_owner or not project.github_repo:
        raise RepositoryImportError(
            "URL-only project has no GitHub repository to import."
        )
    result = engine_importer.ensure_snapshot(
        project.github_owner,
        project.github_repo,
        project.imported_commit_sha,
        repository_id=project.repository_id,
    )
    # Backfill: a re-import after a wipe (or with a previously null
    # SHA) resolves the exact commit; keep the durable row honest so
    # investigation confidence is not capped by a stale/null SHA.
    # The caller owns the DB session/commit.
    if result.imported_commit_sha:
        project.imported_commit_sha = result.imported_commit_sha
    if result.repository_id:
        project.repository_id = result.repository_id
    return result
