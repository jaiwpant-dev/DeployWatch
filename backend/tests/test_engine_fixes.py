"""Super-debug engine fixes: search flood, SHA backfill, refresh."""
from __future__ import annotations

import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from app.engine.config import EngineSettings
from app.engine.errors import EngineError
from app.engine.importer import GitHubEngineImporter
from app.engine.routes import search_repository

def make_zip(entries):
    payload = BytesIO()
    with ZipFile(payload, "w", ZIP_DEFLATED) as a:
        for n, c in entries.items(): a.writestr(n, c)
    return payload.getvalue()

ZIP1 = make_zip({"repo-main/a.py": "x = 1\ny = 2\n"})
ZIP2 = make_zip(
    {"repo-main/a.py": "x = 1\ny = 2\nz = 3\n", "repo-main/b.py": "z\n"}
)
SHA1, SHA2 = "a"*40, "b"*40

class EngineFixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["ENGINE_STORAGE_DIR"] = self.tmp.name
        self.settings = EngineSettings(storage_dir=Path(self.tmp.name))
        self.sha = SHA1; self.zip = ZIP1; self.downloads = 0
        def dl(owner, repo, ref):
            self.downloads += 1; return self.zip
        self.imp = GitHubEngineImporter(self.settings, downloader=dl,
            sha_resolver=lambda o, r, ref, token=None: self.sha)
    def tearDown(self): self.tmp.cleanup()

    def test_blank_search_422(self):
        r = self.imp.import_repository("o", "repo")
        with self.assertRaises(EngineError) as cm:
            search_repository(r.repository_id, q="   ")
        self.assertEqual(cm.exception.status_code, 422)

    def test_search_limit_caps(self):
        r = self.imp.import_repository("o", "repo")
        out = search_repository(r.repository_id, q="=", limit=1)
        self.assertEqual(len(out["matches"]), 1); self.assertTrue(out["truncated"])

    def test_null_sha_snapshot_reimports_exact_commit(self):
        self.sha = None
        r = self.imp.import_repository("o", "repo")
        self.assertIsNone(r.imported_commit_sha)
        self.sha = SHA2
        self.zip = ZIP2
        r2 = self.imp.ensure_snapshot(
            "o", "repo", None, repository_id=r.repository_id
        )
        self.assertEqual(r2.imported_commit_sha, SHA2)
        self.assertEqual(r2.repository_id, r.repository_id)

    def test_refresh_replaces_stale_and_noops_when_current(self):
        r = self.imp.import_repository("o", "repo")
        self.sha = SHA2
        self.zip = ZIP2
        r2 = self.imp.refresh_snapshot("o", "repo", r.repository_id)
        self.assertEqual(r2.imported_commit_sha, SHA2)
        self.assertEqual(r2.file_count, 2)
        d = self.downloads
        self.imp.refresh_snapshot("o", "repo", r.repository_id)
        self.assertEqual(self.downloads, d)

if __name__ == "__main__": unittest.main()
