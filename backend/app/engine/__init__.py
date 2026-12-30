"""Engine module: the CodeSense engine inside DeployWatch.

Repository import, flowchart dependency map, search, and citation grounding.
Owner: Neeraj. This module knows nothing about monitors or incidents.
Imported code is never executed.

The public seam for the DeployWatch core is ``GitHubEngineImporter``
(``import_repository(owner, repo) -> ImportResult``, raising
``RepositoryImportError`` on failure).
"""

from app.engine.errors import EngineError, RepositoryImportError
from app.engine.importer import GitHubEngineImporter, ImportResult

__all__ = [
    "EngineError",
    "GitHubEngineImporter",
    "ImportResult",
    "RepositoryImportError",
]
