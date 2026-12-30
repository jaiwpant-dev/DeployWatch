"""Investigation module: failure correlation with cited evidence.

GitHub compare between the previous and suspected deployment
commits, affected-module mapping on the engine flow graph, snapshot
citations, honest confidence grading, and an optional
citation-validated LLM hypothesis — assembled in the frozen contract
shape and persisted per incident. Without a configured/working LLM
results carry ``llm_available: false`` and ``explanation: null``
with deterministic evidence intact.

Owner: Neeraj. Suspected is suspicion, never blame.
"""

from app.investigation.compare import (
    ChangedFile,
    CompareError,
    CompareResult,
    fetch_compare,
)
from app.investigation.service import build_investigation

__all__ = [
    "ChangedFile",
    "CompareError",
    "CompareResult",
    "build_investigation",
    "fetch_compare",
]
