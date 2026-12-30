from __future__ import annotations

import json
import unittest
from typing import Self
from urllib.error import HTTPError, URLError

from app.investigation.compare import (
    GITHUB_COMPARE_FILE_LIMIT,
    CompareError,
    fetch_compare,
    parse_compare_payload,
)

BASE = "a" * 40
HEAD = "b" * 40


def payload(files: list[dict]) -> dict:
    return {
        "status": "ahead",
        "ahead_by": 2,
        "behind_by": 0,
        "total_commits": 2,
        "files": files,
    }


class FakeResponse:
    def __init__(self, body: dict) -> None:
        self._body = json.dumps(body).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class ParseCompareTests(unittest.TestCase):
    def test_parses_changed_files_with_rename(self) -> None:
        result = parse_compare_payload(
            payload(
                [
                    {
                        "filename": "backend/app/api/routes.py",
                        "status": "modified",
                        "additions": 10,
                        "deletions": 2,
                        "changes": 12,
                    },
                    {
                        "filename": "backend/app/new_name.py",
                        "previous_filename": "backend/app/old_name.py",
                        "status": "renamed",
                        "additions": 0,
                        "deletions": 0,
                        "changes": 0,
                    },
                ]
            ),
            base_sha=BASE,
            head_sha=HEAD,
        )
        self.assertEqual(result.status, "ahead")
        self.assertEqual(result.ahead_by, 2)
        self.assertFalse(result.truncated)
        self.assertEqual(
            result.changed_paths,
            ["backend/app/api/routes.py", "backend/app/new_name.py"],
        )
        self.assertEqual(result.files[1].previous_path, "backend/app/old_name.py")

    def test_file_list_at_api_cap_is_marked_truncated(self) -> None:
        files = [
            {"filename": f"src/file_{index}.py", "status": "modified"}
            for index in range(GITHUB_COMPARE_FILE_LIMIT)
        ]
        result = parse_compare_payload(payload(files), base_sha=BASE, head_sha=HEAD)
        self.assertTrue(result.truncated)
        self.assertEqual(len(result.files), GITHUB_COMPARE_FILE_LIMIT)

    def test_missing_files_list_is_empty_not_an_error(self) -> None:
        result = parse_compare_payload(
            {"status": "identical"}, base_sha=BASE, head_sha=HEAD
        )
        self.assertEqual(result.files, ())
        self.assertFalse(result.truncated)

    def test_unexpected_payload_raises_clear_error(self) -> None:
        with self.assertRaises(CompareError):
            parse_compare_payload(["nope"], base_sha=BASE, head_sha=HEAD)


class FetchCompareTests(unittest.TestCase):
    def test_fetch_builds_compare_url_and_sends_token(self) -> None:
        seen: dict[str, object] = {}

        def opener(request, timeout=None):
            seen["url"] = request.full_url
            seen["auth"] = request.headers.get("Authorization")
            seen["timeout"] = timeout
            return FakeResponse(payload([]))

        result = fetch_compare(
            "owner",
            "repo",
            BASE,
            HEAD,
            token="token-for-test",
            opener=opener,
        )
        self.assertEqual(
            seen["url"],
            f"https://api.github.com/repos/owner/repo/compare/{BASE}...{HEAD}",
        )
        self.assertEqual(seen["auth"], "Bearer token-for-test")
        self.assertEqual(result.base_sha, BASE)

    def test_fetch_404_is_compare_not_found(self) -> None:
        def opener(request, timeout=None):
            raise HTTPError(request.full_url, 404, "Not Found", None, None)

        with self.assertRaises(CompareError) as caught:
            fetch_compare("owner", "repo", BASE, HEAD, opener=opener)
        self.assertEqual(caught.exception.status_code, 404)
        self.assertEqual(caught.exception.code, "compare_not_found")

    def test_fetch_rate_limit_and_network_errors_are_clear(self) -> None:
        def rate_limited(request, timeout=None):
            raise HTTPError(request.full_url, 403, "Forbidden", None, None)

        with self.assertRaises(CompareError) as caught:
            fetch_compare("owner", "repo", BASE, HEAD, opener=rate_limited)
        self.assertEqual(caught.exception.code, "compare_rate_limited")

        def unreachable(request, timeout=None):
            raise URLError("no network")

        with self.assertRaises(CompareError) as caught:
            fetch_compare("owner", "repo", BASE, HEAD, opener=unreachable)
        self.assertEqual(caught.exception.status_code, 502)

    def test_invalid_refs_rejected_before_any_request(self) -> None:
        def opener(request, timeout=None):
            raise AssertionError("must not be called")

        for base, head in [("../etc", HEAD), (BASE, "a b"), ("", HEAD)]:
            with self.assertRaises(CompareError):
                fetch_compare("owner", "repo", base, head, opener=opener)
        with self.assertRaises(CompareError):
            fetch_compare("own/er", "repo", BASE, HEAD, opener=opener)


if __name__ == "__main__":
    unittest.main()
