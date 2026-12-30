"""LLM hypothesis for an investigation, citation-validated.

The deterministic evidence (changed files, affected modules, citations,
confidence) is built first and stands on its own. The LLM only writes
a hypothesis over that evidence: it must cite paths from the citation
list, and any failure — no key configured, provider error, malformed
output, or a cited path that is not in the evidence — falls back to
the contract's LLM-unavailable shape (``llm_available: false``,
``explanation: null``). Nothing is faked, and the wording is a
hypothesis about a *suspected* deployment, never blame.
"""

from __future__ import annotations

import json
from typing import Any

from app.engine.llm_service import LLMService, LLMServiceError

_SCHEMA = {
    "type": "object",
    "properties": {
        "explanation": {"type": "string", "minLength": 1, "maxLength": 2000},
        "cited_paths": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 12,
        },
    },
    "required": ["explanation", "cited_paths"],
    "additionalProperties": False,
}

_SYSTEM = (
    "You write a short failure-investigation hypothesis for DeployWatch. "
    "The deployment is suspected, never proven: use hypothesis language "
    "('may', 'could'), never blame. Use only the evidence given; cite "
    "only paths from the citations list, in cited_paths. Start the "
    "explanation with 'Hypothesis:'. Keep it under 120 words."
)


async def generate_explanation(
    evidence: dict[str, Any], llm: LLMService | None = None
) -> str | None:
    """Hypothesis text, or None when the LLM is unavailable/invalid."""
    citations = evidence.get("citations") or []
    if not evidence.get("changed_files") or not citations:
        return None
    allowed = {str(item.get("path")) for item in citations}
    prompt = json.dumps(
        {
            "confidence": evidence.get("confidence"),
            "compare_range": evidence.get("compare_range"),
            "changed_files": evidence.get("changed_files"),
            "affected_modules": evidence.get("affected_modules"),
            "check_first": evidence.get("check_first"),
            "citations": citations,
        }
    )
    try:
        result = await (llm or LLMService()).generate_json(_SYSTEM, prompt, _SCHEMA)
    except LLMServiceError:
        return None
    if not isinstance(result, dict):
        return None
    explanation = result.get("explanation")
    cited = result.get("cited_paths")
    if not isinstance(explanation, str) or not explanation.strip():
        return None
    if not isinstance(cited, list) or not cited:
        return None
    if any(not isinstance(path, str) or path not in allowed for path in cited):
        return None
    return explanation.strip()[:2000]
