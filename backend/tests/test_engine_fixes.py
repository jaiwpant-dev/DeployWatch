"""Super-debug engine fixes: search flood, SHA backfill, refresh."""

from __future__ import annotations

import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from app.engine.config import EngineSettings, get_engine_settings
from app.engine.errors import EngineError
from app.engine.importer import GitHubEngineImporter
from app.engine.routes import search_repository


def make_zip(entries):
    payload = BytesIO()
    with ZipFile(payload, "w", ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return payload.getvalue()


ZIP1 = make_zip({"repo-main/a.py": "x = 1\ny = 2\n"})
ZIP2 = make_zip(
    {"repo-main/a.py": "x = 1\ny = 2\nz = 3\n", "repo-main/b.py": "z\n"}
)
SHA1 = "a" * 40
SHA2 = "b" * 40


class EngineFixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_storage = os.environ.get("ENGINE_STORAGE_DIR")
        os.environ["ENGINE_STORAGE_DIR"] = self.tmp.name
        # get_engine_settings is lru_cached; other tests may have
        # populated it with the default storage dir before we ran.
        get_engine_settings.cache_clear()
        self.settings = EngineSettings(storage_dir=Path(self.tmp.name))
        self.sha = SHA1
        self.zip = ZIP1
        self.downloads = 0

        def downloader(owner, repo, ref):
            self.downloads += 1
            return self.zip

        self.imp = GitHubEngineImporter(
            self.settings,
            downloader=downloader,
            sha_resolver=lambda owner, repo, ref, token=None: self.sha,
        )

    def tearDown(self):
        get_engine_settings.cache_clear()
        if self._old_storage is None:
            os.environ.pop("ENGINE_STORAGE_DIR", None)
        else:
            os.environ["ENGINE_STORAGE_DIR"] = self._old_storage
        self.tmp.cleanup()

    def test_blank_search_422(self):
        result = self.imp.import_repository("o", "repo")
        with self.assertRaises(EngineError) as caught:
            search_repository(result.repository_id, q="   ")
        self.assertEqual(caught.exception.status_code, 422)

    def test_search_limit_caps(self):
        result = self.imp.import_repository("o", "repo")
        # Direct call: FastAPI Query defaults are not resolved, so
        # context_lines must be passed explicitly.
        out = search_repository(
            result.repository_id, q="=", context_lines=0, limit=1
        )
        self.assertEqual(len(out["matches"]), 1)
        self.assertTrue(out["truncated"])

    def test_null_sha_snapshot_reimports_exact_commit(self):
        self.sha = None
        result = self.imp.import_repository("o", "repo")
        self.assertIsNone(result.imported_commit_sha)
        self.sha = SHA2
        self.zip = ZIP2
        refreshed = self.imp.ensure_snapshot(
            "o", "repo", None, repository_id=result.repository_id
        )
        self.assertEqual(refreshed.imported_commit_sha, SHA2)
        self.assertEqual(refreshed.repository_id, result.repository_id)

    def test_refresh_replaces_stale_and_noops_when_current(self):
        result = self.imp.import_repository("o", "repo")
        self.sha = SHA2
        self.zip = ZIP2
        refreshed = self.imp.refresh_snapshot(
            "o", "repo", result.repository_id
        )
        self.assertEqual(refreshed.imported_commit_sha, SHA2)
        self.assertEqual(refreshed.file_count, 2)
        downloads = self.downloads
        self.imp.refresh_snapshot("o", "repo", result.repository_id)
        self.assertEqual(self.downloads, downloads)


if __name__ == "__main__":
    unittest.main()
