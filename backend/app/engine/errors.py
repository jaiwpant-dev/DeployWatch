"""Engine errors, shaped for the contract error envelope.

Every error carries an HTTP status, a stable machine code, and a safe
user-facing message. ``RepositoryImportError`` is the exception the
DeployWatch core seam (``deploywatch/engine_hook.py`` in PR #2) expects
the real importer to raise so project creation can answer
``422 repository_import_failed`` with no project created.
"""

from __future__ import annotations


class EngineError(Exception):
    status_code = 500
    code = "engine_error"
    message = "The engine could not complete the request."

    def __init__(
        self, message: str | None = None, *, status_code: int | None = None
    ) -> None:
        super().__init__(message or self.message)
        if message:
            self.message = message
        if status_code is not None:
            self.status_code = status_code


class RepositoryImportError(EngineError):
    """Import failed; no snapshot was stored."""

    status_code = 422
    code = "repository_import_failed"
    message = "Repository import failed."


class InvalidGitHubUrlError(RepositoryImportError):
    code = "invalid_github_url"


class RepositoryNotFoundError(EngineError):
    status_code = 404
    code = "repository_not_found"
    message = "Repository not found."
