"""Engine import tests: URL parsing, SHA resolution, storage, re-import.

Adapted from CodeSense ``test_github_import.py`` / ``test_repository_map.py``
and extended for the DeployWatch contract (``imported_commit_sha``,
re-import on demand). No network: download and SHA resolution are faked.
"""

from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi.testclient import TestClient

from app.engine.config import EngineSettings
from app.engine.errors import InvalidGitHubUrlError, RepositoryImportError
from app.engine.importer import (
    GitHubEngineImporter,
    parse_github_url,
    resolve_commit_sha,
)

FAKE_SHA = "a" * 40


def make_zip(entries: dict[str, bytes | str]) -> bytes:
    payload = BytesIO()
    with ZipFile(payload, "w", ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return payload.getvalue()


REPO_ZIP = make_zip(
    {
        "repo-main/backend/app/main.py": "from app.engine import routes\n",
        "repo-main/backend/app/engine/routes.py": "router = None\n",
        "repo-main/README.md": "hi\n",
        "repo-main/.env": "SECRET=do-not-store\n",
        "repo-main/node_modules/pkg/index.js": "x\n",
    }
)


class ParseGitHubUrlTests(unittest.TestCase):
    def test_variants(self):
        self.assertEqual(
            parse_github_url("https://github.com/owner/repo"),
            ("owner", "repo", None),
        )
        self.assertEqual(
            parse_github_url("https://github.com/owner/repo.git"),
            ("owner", "repo", None),
        )
        self.assertEqual(
            parse_github_url("https://github.com/owner/repo/tree/feature/x"),
            ("owner", "repo", "feature/x"),
        )
        self.assertEqual(
            parse_github_url("git@github.com:owner/repo.git"),
            ("owner", "repo", None),
        )
        for bad in (
            "https://example.com/owner/repo",
            "https://github.com/owner",
            "https://github.com/owner/repo/issues/1",
            "not a url",
        ):
            with self.subTest(url=bad), self.assertRaises(InvalidGitHubUrlError):
                parse_github_url(bad)


class ResolveCommitShaTests(unittest.TestCase):
    def test_resolves_sha_and_sends_token(self):
        seen = {}

        def fake_opener(request, timeout):
            seen["url"] = request.full_url
            seen["auth"] = request.get_header("Authorization")
            return io.BytesIO(json.dumps({"sha": FAKE_SHA}).encode())

        sha = resolve_commit_sha("owner", "repo", None, token="t", opener=fake_opener)
        self.assertEqual(sha, FAKE_SHA)
        self.assertIn("/repos/owner/repo/commits/HEAD", seen["url"])
        self.assertEqual(seen["auth"], "Bearer t")

    def test_failure_returns_none(self):
        def boom(request, timeout):
            raise OSError("no network")

        self.assertIsNone(resolve_commit_sha("o", "r", None, opener=boom))

    def test_api_rate_limit_falls_back_to_git_refs(self):
        # Render shared egress exhausts the unauthenticated REST API
        # limit; info/refs must still resolve HEAD without a token.
        def pkt(payload: bytes) -> bytes:
            return f"{len(payload) + 4:04x}".encode() + payload

        body = (
            pkt(b"# service=git-upload-pack\n")
            + b"0000"
            + pkt(FAKE_SHA.encode() + b" HEAD\x00multi_ack symref=HEAD:refs/heads/main\n")
            + pkt(FAKE_SHA.encode() + b" refs/heads/main\n")
            + b"0000"
        )
        seen = []

        def fake_opener(request, timeout):
            seen.append(request.full_url)
            if "api.github.com" in request.full_url:
                raise OSError("rate limited")
            return io.BytesIO(body)

        sha = resolve_commit_sha("owner", "repo", None, opener=fake_opener)
        self.assertEqual(sha, FAKE_SHA)
        self.assertTrue(any("info/refs" in url for url in seen))


class ImporterTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.settings = EngineSettings(storage_dir=Path(self.temp_dir.name) / "imports")
        self.downloads: list[tuple[str, str, str | None]] = []

        def fake_download(owner, repo, ref):
            self.downloads.append((owner, repo, ref))
            return REPO_ZIP

        self.importer = GitHubEngineImporter(
            self.settings,
            downloader=fake_download,
            sha_resolver=lambda owner, repo, ref, token=None: FAKE_SHA,
        )

    def test_import_strips_top_level_excludes_secrets_records_sha(self):
        result = self.importer.import_repository("owner", "repo")
        self.assertEqual(result.imported_commit_sha, FAKE_SHA)
        # Exact resolved commit is downloaded, not a moving branch.
        self.assertEqual(self.downloads, [("owner", "repo", FAKE_SHA)])
        root = self.settings.storage_dir / result.repository_id
        stored = sorted(
            path.relative_to(root).as_posix()
            for path in root.rglob("*")
            if path.is_file()
        )
        self.assertEqual(
            stored,
            [
                "README.md",
                "backend/app/engine/routes.py",
                "backend/app/main.py",
            ],
        )

    def test_sha_resolution_failure_imports_with_null_sha(self):
        importer = GitHubEngineImporter(
            self.settings,
            downloader=lambda owner, repo, ref: REPO_ZIP,
            sha_resolver=lambda owner, repo, ref, token=None: None,
        )
        result = importer.import_repository("owner", "repo")
        self.assertIsNone(result.imported_commit_sha)

    def test_import_failure_raises_repository_import_error(self):
        def fail(owner, repo, ref):
            raise RepositoryImportError("GitHub repository not found.")

        importer = GitHubEngineImporter(
            self.settings,
            downloader=fail,
            sha_resolver=lambda owner, repo, ref, token=None: FAKE_SHA,
        )
        with self.assertRaises(RepositoryImportError):
            importer.import_repository("owner", "missing")

    def test_ensure_snapshot_reimports_after_wipe(self):
        result = self.importer.import_repository("owner", "repo")
        shutil.rmtree(self.settings.storage_dir / result.repository_id)
        restored = self.importer.ensure_snapshot(
            "owner", "repo", FAKE_SHA, repository_id=result.repository_id
        )
        self.assertEqual(restored.repository_id, result.repository_id)
        self.assertTrue(
            (self.settings.storage_dir / result.repository_id / "README.md").is_file()
        )
        # Second call is a no-op download-wise.
        downloads_before = len(self.downloads)
        self.importer.ensure_snapshot(
            "owner", "repo", FAKE_SHA, repository_id=result.repository_id
        )
        self.assertEqual(len(self.downloads), downloads_before)


class EngineEndpointTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.env = patch.dict(
            "os.environ",
            {"ENGINE_STORAGE_DIR": str(Path(self.temp_dir.name) / "imports")},
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        from app.engine.config import get_engine_settings

        get_engine_settings.cache_clear()
        self.addCleanup(get_engine_settings.cache_clear)
        from app.main import app

        self.client = TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def test_import_map_search_round_trip(self):
        with (
            patch("app.engine.importer.download_github_zip", return_value=REPO_ZIP),
            patch("app.engine.importer.resolve_commit_sha", return_value=FAKE_SHA),
        ):
            response = self.client.post(
                "/engine/import",
                json={"github_url": "https://github.com/owner/repo"},
            )
            self.assertEqual(response.status_code, 201, response.text)
            body = response.json()
            self.assertEqual(body["imported_commit_sha"], FAKE_SHA)
            repository_id = body["repository_id"]

            map_response = self.client.get(f"/engine/repositories/{repository_id}/map")
            self.assertEqual(map_response.status_code, 200, map_response.text)
            flow = map_response.json()
            self.assertTrue(flow["nodes"])
            self.assertIn("edges", flow)
            self.assertIn("groups", flow)

            search = self.client.get(
                f"/engine/repositories/{repository_id}/search",
                params={"q": "router"},
            )
            self.assertEqual(search.status_code, 200, search.text)
            self.assertTrue(search.json()["matches"])

    def test_import_rejects_non_github_url_with_envelope(self):
        response = self.client.post(
            "/engine/import", json={"github_url": "https://example.com/a/b"}
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "invalid_github_url")
        self.assertIn(
            "github.com/owner/repository", response.json()["error"]["message"]
        )

    def test_map_unknown_repository_is_404_envelope(self):
        response = self.client.get(
            "/engine/repositories/00000000-0000-0000-0000-000000000000/map"
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "repository_not_found")


if __name__ == "__main__":
    unittest.main()
