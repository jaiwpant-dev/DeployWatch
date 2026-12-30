from __future__ import annotations

import unittest
from datetime import UTC, datetime

from app.investigation.citations import (
    citations_from_snapshot,
    citations_from_snippets,
)
from app.investigation.compare import ChangedFile, CompareResult
from app.investigation.service import CONTRACT_KEYS, build_investigation

BASE = "a" * 40
HEAD = "b" * 40
NOW = datetime(2026, 12, 30, tzinfo=UTC)

CONTENTS = {
    "backend/app/main.py": ("from app.api.routes import router\n\napp = object()\n"),
    "backend/app/api/routes.py": (
        "from app.services.billing import charge\n"
        "\n"
        "router = object()\n"
        "\n"
        "def pay():\n"
        "    return charge()\n"
    ),
    "backend/app/services/billing.py": ("def charge():\n    return True\n"),
}


def fetcher(files: list[ChangedFile], *, truncated: bool = False):
    def fetch(owner, repo, base, head, token=None):
        return CompareResult(
            base_sha=base,
            head_sha=head,
            status="ahead",
            ahead_by=1,
            total_commits=1,
            files=tuple(files),
            truncated=truncated,
        )

    return fetch


def build(**overrides):
    kwargs = {
        "incident_id": "incident-1",
        "suspected_deployment_id": "deployment-2",
        "base_sha": BASE,
        "head_sha": HEAD,
        "owner": "owner",
        "repo": "repo",
        "imported_commit_sha": HEAD,
        "snapshot_contents": CONTENTS,
        "compare_fetcher": fetcher(
            [ChangedFile(path="backend/app/services/billing.py", status="modified")]
        ),
        "investigation_id": "investigation-1",
        "now": NOW,
    }
    kwargs.update(overrides)
    return build_investigation(**kwargs)


class ServiceShapeTests(unittest.TestCase):
    def test_exact_contract_keys_and_high_confidence(self) -> None:
        result = build()
        self.assertEqual(tuple(result.keys()), CONTRACT_KEYS)
        self.assertEqual(result["id"], "investigation-1")
        self.assertEqual(result["incident_id"], "incident-1")
        self.assertEqual(result["suspected_deployment_id"], "deployment-2")
        self.assertEqual(result["compare_range"], {"base_sha": BASE, "head_sha": HEAD})
        self.assertEqual(result["confidence"], "high")
        self.assertEqual(result["changed_files"], ["backend/app/services/billing.py"])
        affected_paths = {item["path"] for item in result["affected_modules"]}
        self.assertIn("backend/app/api/routes.py", affected_paths)
        self.assertEqual(result["check_first"], ["backend/app/services/billing.py"])
        self.assertIsNone(result["explanation"])
        self.assertFalse(result["llm_available"])
        self.assertTrue(result["citations"])
        for citation in result["citations"]:
            self.assertEqual(set(citation.keys()), {"path", "start_line", "end_line"})
            self.assertGreaterEqual(citation["start_line"], 1)
            self.assertGreaterEqual(citation["end_line"], citation["start_line"])
        self.assertEqual(result["created_at"], "2026-12-30T00:00:00Z")

    def test_unknown_sha_is_low_with_empty_changed_files(self) -> None:
        for base, head in [(None, HEAD), (BASE, None), (None, None), ("", HEAD)]:
            result = build(base_sha=base, head_sha=head)
            self.assertEqual(tuple(result.keys()), CONTRACT_KEYS)
            self.assertEqual(result["confidence"], "low")
            self.assertEqual(result["changed_files"], [])
            self.assertEqual(result["affected_modules"], [])
            self.assertEqual(result["citations"], [])
            self.assertEqual(
                result["compare_range"],
                {"base_sha": base or None, "head_sha": head},
            )

    def test_no_changed_files_is_low(self) -> None:
        result = build(compare_fetcher=fetcher([]))
        self.assertEqual(result["confidence"], "low")
        self.assertEqual(result["changed_files"], [])

    def test_medium_when_no_affected_mapping(self) -> None:
        result = build(
            compare_fetcher=fetcher(
                [ChangedFile(path="docs/new-page.md", status="added")]
            )
        )
        self.assertEqual(result["confidence"], "medium")
        self.assertEqual(result["affected_modules"], [])
        self.assertEqual(result["changed_files"], ["docs/new-page.md"])

    def test_medium_when_imported_commit_sha_unknown(self) -> None:
        result = build(imported_commit_sha=None)
        self.assertEqual(result["confidence"], "medium")
        self.assertTrue(result["affected_modules"])
        self.assertTrue(result["citations"])

    def test_medium_when_compare_truncated(self) -> None:
        result = build(
            compare_fetcher=fetcher(
                [
                    ChangedFile(
                        path="backend/app/services/billing.py",
                        status="modified",
                    )
                ],
                truncated=True,
            )
        )
        self.assertEqual(result["confidence"], "medium")

    def test_medium_when_no_citations(self) -> None:
        result = build(snapshot_contents=None, snippets=[])
        # No snapshot and no graph: no mapping and no citations.
        self.assertEqual(result["confidence"], "medium")
        self.assertEqual(result["citations"], [])


class CitationTests(unittest.TestCase):
    def test_snippet_citations_filtered_to_evidence_files(self) -> None:
        citations = citations_from_snippets(
            [
                {"path": "backend/app/api/routes.py", "start_line": 5, "end_line": 6},
                {"path": "unrelated.py", "start_line": 1, "end_line": 2},
                {"path": "backend/app/api/routes.py", "start_line": 5, "end_line": 6},
                {"path": "backend/app/api/routes.py", "start_line": 0, "end_line": 0},
            ],
            ["backend/app/api/routes.py"],
        )
        self.assertEqual(len(citations), 1)
        self.assertEqual(citations[0].start_line, 5)

    def test_snapshot_citations_anchor_on_definitions(self) -> None:
        citations = citations_from_snapshot(
            CONTENTS, ["backend/app/services/billing.py", "missing.py"]
        )
        self.assertEqual(len(citations), 1)
        self.assertEqual(citations[0].path, "backend/app/services/billing.py")
        self.assertEqual(citations[0].start_line, 1)
        self.assertLessEqual(citations[0].end_line, 2)


if __name__ == "__main__":
    unittest.main()
