"""GitHub repository importer: the real engine importer.

URL parsing, ref validation, and the codeload ZIP download are lifted
from CodeSense ``backend/app/main.py`` without behaviour change. On top
of that, the importer resolves the exact commit SHA through the GitHub
API before downloading, then downloads that exact commit, so
``imported_commit_sha`` names the snapshot actually held. If SHA
resolution fails (rate limit, network), the snapshot still imports from
the requested ref and ``imported_commit_sha`` is ``None`` — the contract
state where investigation confidence is capped at ``medium``.

``GitHubEngineImporter`` satisfies the DeployWatch core seam
(``EngineImporter`` protocol in PR #2): ``import_repository(owner,
repo)`` returns ``ImportResult`` and raises ``RepositoryImportError``
on failure, so no project is created for a failed import.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlparse
from urllib.request import Request, urlopen

from app.engine.config import EngineSettings, get_engine_settings
from app.engine.errors import InvalidGitHubUrlError, RepositoryImportError
from app.engine.storage import (
    MAX_UPLOAD_BYTES,
    _mb,
    read_metadata,
    snapshot_exists,
    store_repository_zip,
    write_metadata,
)

logger = logging.getLogger(__name__)

DOWNLOAD_TIMEOUT_SECONDS = 30
GITHUB_API_TIMEOUT_SECONDS = 15


@dataclass(frozen=True)
class ImportResult:
    repository_id: str
    imported_commit_sha: str | None
    github_owner: str
    github_repo: str
    file_count: int
    total_bytes: int


def parse_github_url(raw_url: str) -> tuple[str, str, str | None]:
    """Return (owner, repo, ref) for a public github.com repository URL."""
    url = raw_url.strip()
    ssh_match = re.match(r"^git@github\.com:([^/]+)/(.+?)(?:\.git)?$", url)
    if ssh_match:
        owner, repo = ssh_match.group(1), ssh_match.group(2)
        ref = None
    else:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in (
            "github.com",
            "www.github.com",
        ):
            raise InvalidGitHubUrlError(
                message=(
                    "Paste a GitHub repository URL like "
                    "https://github.com/owner/repository"
                ),
            )
        if parsed.username or parsed.password or parsed.port:
            raise InvalidGitHubUrlError(
                message="GitHub URL must not contain credentials."
            )
        segments = [unquote(part) for part in parsed.path.split("/") if part]
        if len(segments) < 2:
            raise InvalidGitHubUrlError(
                message=(
                    "Paste a GitHub repository URL like "
                    "https://github.com/owner/repository"
                ),
            )
        owner, repo = segments[0], segments[1]
        repo = repo.removesuffix(".git")
        ref = None
        if len(segments) > 2:
            if segments[2] == "tree" and len(segments) > 3:
                ref = "/".join(segments[3:])
            else:
                raise InvalidGitHubUrlError(
                    message=(
                        "Paste the repository root URL "
                        "(https://github.com/owner/repository), optionally "
                        "with /tree/<branch>."
                    ),
                )

    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?", owner):
        raise InvalidGitHubUrlError(message="Invalid GitHub owner name.")
    if repo in (".", "..") or not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", repo):
        raise InvalidGitHubUrlError(message="Invalid GitHub repository name.")
    return owner, repo, ref


def validate_ref(ref: str | None) -> str | None:
    if ref is None:
        return None
    ref = ref.strip()
    if (
        not ref
        or len(ref) > 200
        or not re.fullmatch(r"[A-Za-z0-9._/-]+", ref)
        or ".." in ref
        or "//" in ref
        or ref.startswith(("/", "-", "."))
        or ref.endswith(("/", "."))
    ):
        raise InvalidGitHubUrlError(message="Invalid branch or tag name.")
    return ref


def download_github_zip(owner: str, repo: str, ref: str | None) -> bytes:
    # Download the codeload ZIP archive; never shell out to git with user input.
    archive_ref = quote(ref or "HEAD", safe="/")
    download_url = (
        f"https://codeload.github.com/{quote(owner)}/{quote(repo)}/zip/{archive_ref}"
    )
    request = Request(
        download_url,
        headers={"User-Agent": "DeployWatch-Engine/0.1", "Accept": "application/zip"},
    )
    try:
        with urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
            chunks: list[bytes] = []
            total = 0
            while chunk := response.read(64 * 1024):
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise RepositoryImportError(
                        status_code=413,
                        message=(
                            f"GitHub repository archive is larger than "
                            f"{_mb(MAX_UPLOAD_BYTES)}. Upload a ZIP without "
                            "node_modules/.venv instead."
                        ),
                    )
                chunks.append(chunk)
    except HTTPError as exc:
        if exc.code == 404:
            raise RepositoryImportError(
                status_code=404,
                message=(
                    "GitHub repository not found. Check the URL and branch — "
                    "private repositories cannot be imported this way; make "
                    "the repo public."
                ),
            ) from None
        if exc.code == 429:
            raise RepositoryImportError(
                status_code=429,
                message="GitHub rate limit hit. Wait a few minutes and try again.",
            ) from None
        raise RepositoryImportError(
            status_code=502,
            message=(
                f"GitHub refused the download (HTTP {exc.code}). The repo may "
                "be private or rate-limited; make it public."
            ),
        ) from None
    except (URLError, TimeoutError, OSError):
        raise RepositoryImportError(
            status_code=502,
            message="Could not reach GitHub to download the repository. Try again.",
        ) from None

    contents = b"".join(chunks)
    if not contents.startswith(b"PK"):
        raise RepositoryImportError(
            status_code=502, message="GitHub did not return a ZIP archive."
        )
    return contents


def resolve_commit_sha(
    owner: str,
    repo: str,
    ref: str | None,
    *,
    token: str | None = None,
    opener: Callable = urlopen,
) -> str | None:
    """Exact commit SHA for ``ref`` (default branch when ``None``).

    Returns ``None`` on any failure; the caller then imports from the
    ref and records ``imported_commit_sha = None`` per the contract.
    """
    api_ref = quote(ref or "HEAD", safe="")
    request = Request(
        f"https://api.github.com/repos/{quote(owner)}/{quote(repo)}/commits/{api_ref}",
        headers={
            "User-Agent": "DeployWatch-Engine/0.1",
            "Accept": "application/vnd.github+json",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
    )
    payload = None
    for _attempt in range(2):  # one retry: transient network failures happen
        try:
            with opener(request, timeout=GITHUB_API_TIMEOUT_SECONDS) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except HTTPError as exc:
            # 403 here is usually the unauthenticated GitHub API rate
            # limit on shared hosting egress; log it so a null SHA is
            # diagnosable from hosting logs instead of silent.
            logger.warning(
                "SHA resolution failed for %s/%s: HTTP %s", owner, repo, exc.code
            )
            payload = None
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            logger.warning("SHA resolution failed for %s/%s: %s", owner, repo, exc)
            payload = None
    if payload is not None:
        sha = payload.get("sha") if isinstance(payload, dict) else None
        if isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{40}", sha):
            return sha
    # Fallback: git smart-HTTP ref advertisement. The REST API's
    # unauthenticated rate limit is per-egress-IP, so on shared
    # hosting (Render free tier) it is exhausted by other tenants and
    # SHA resolution kept failing even though the repo is public.
    # info/refs is not API-rate-limited and needs no token.
    return _resolve_sha_via_git_refs(owner, repo, ref, opener=opener)


def _resolve_sha_via_git_refs(owner, repo, ref, *, opener=urlopen):
    """Exact commit SHA from ``git-upload-pack`` ref advertisement.

    Parses pkt-lines: ``<sha> HEAD`` for the default branch, or
    ``<sha> refs/heads/<ref>`` / ``refs/tags/<ref>`` (preferring the
    peeled ``^{}`` line for annotated tags). Returns None on failure.
    """
    request = Request(
        f"https://github.com/{quote(owner)}/{quote(repo)}"
        "/info/refs?service=git-upload-pack",
        headers={"User-Agent": "DeployWatch-Engine/0.1"},
    )
    try:
        with opener(request, timeout=GITHUB_API_TIMEOUT_SECONDS) as response:
            raw = response.read(1024 * 1024)
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        logger.warning("Git-refs SHA resolution failed for %s/%s: %s", owner, repo, exc)
        return None
    refs: dict[str, str] = {}
    pos = 0
    while pos + 4 <= len(raw):
        try:
            length = int(raw[pos:pos + 4], 16)
        except ValueError:
            break
        if length == 0:
            pos += 4
            continue
        line = raw[pos + 4:pos + length].decode("utf-8", "replace").strip()
        pos += length
        # First ref line carries capabilities after a NUL byte.
        line = line.split("\x00", 1)[0].strip()
        match = re.fullmatch(r"([0-9a-f]{40}) (\S+)", line)
        if match:
            refs[match.group(2)] = match.group(1)
    if ref is None:
        return refs.get("HEAD")
    return (
        refs.get(f"refs/tags/{ref}^{{}}")
        or refs.get(f"refs/heads/{ref}")
        or refs.get(f"refs/tags/{ref}")
    )


class GitHubEngineImporter:
    """Synchronous GitHub importer behind the EngineImporter seam.

    ``downloader`` and ``sha_resolver`` are injectable for tests; the
    defaults hit codeload and the GitHub API.
    """

    def __init__(
        self,
        settings: EngineSettings | None = None,
        *,
        downloader: Callable[[str, str, str | None], bytes] | None = None,
        sha_resolver: Callable[..., str | None] | None = None,
    ) -> None:
        self._settings = settings or get_engine_settings()
        self._downloader = downloader or download_github_zip
        self._sha_resolver = sha_resolver or resolve_commit_sha

    @property
    def storage_dir(self) -> Path:
        return self._settings.storage_dir

    def import_repository(
        self, owner: str, repo: str, ref: str | None = None
    ) -> ImportResult:
        """Import owner/repo synchronously or raise RepositoryImportError."""
        ref = validate_ref(ref)
        sha = self._sha_resolver(owner, repo, ref, token=self._settings.github_token)
        # Download the exact resolved commit when known, so the stored
        # SHA always names the snapshot actually held.
        contents = self._downloader(owner, repo, sha or ref)
        stored = store_repository_zip(
            self.storage_dir,
            contents,
            filename=f"{owner}/{repo}",
            source="github",
            strip_common_top_level=True,
        )
        result = ImportResult(
            repository_id=str(stored["repository_id"]),
            imported_commit_sha=sha,
            github_owner=owner,
            github_repo=repo,
            file_count=int(stored["file_count"]),
            total_bytes=int(stored["total_bytes"]),
        )
        write_metadata(
            self.storage_dir,
            result.repository_id,
            {
                "github_owner": owner,
                "github_repo": repo,
                "imported_commit_sha": sha,
                "ref": ref,
            },
        )
        return result

    def import_github_url(
        self, github_url: str, ref: str | None = None
    ) -> ImportResult:
        owner, repo, url_ref = parse_github_url(github_url)
        return self.import_repository(owner, repo, ref or url_ref)

    def ensure_snapshot(
        self,
        owner: str,
        repo: str,
        imported_commit_sha: str | None,
        repository_id: str | None = None,
    ) -> ImportResult:
        """Re-import on demand after ephemeral storage is wiped.

        If the snapshot for ``repository_id`` still exists, returns it
        without downloading. Otherwise downloads the stored commit
        (falling back to the default branch when the SHA is unknown)
        and restores it under the same repository id when given.
        """
        if repository_id and snapshot_exists(self.storage_dir, repository_id):
            metadata = read_metadata(self.storage_dir, repository_id) or {}
            known_sha = metadata.get("imported_commit_sha") or imported_commit_sha
            if known_sha:
                return ImportResult(
                    repository_id=repository_id,
                    imported_commit_sha=known_sha,
                    github_owner=owner,
                    github_repo=repo,
                    file_count=int(metadata.get("file_count", 0)),
                    total_bytes=int(metadata.get("total_bytes", 0)),
                )
            # SHA unknown: the held snapshot cannot be honestly labelled
            # with a newly resolved SHA (it may predate it), so fall
            # through and re-import the exact resolved commit instead.
            imported_commit_sha = None
            held_metadata = metadata
        else:
            held_metadata = None
        sha = imported_commit_sha or self._sha_resolver(
            owner, repo, None, token=self._settings.github_token
        )
        if held_metadata is not None and not sha:
            # Resolution failed (e.g. GitHub API rate limit). Keep
            # serving the held snapshot honestly with a null SHA;
            # downloading HEAD here would replace it with an equally
            # unlabelled snapshot and waste the download. The route
            # retries the heal after a cooldown.
            logger.warning(
                "Keeping null-SHA snapshot for %s/%s; SHA unresolved",
                owner,
                repo,
            )
            return ImportResult(
                repository_id=repository_id,
                imported_commit_sha=None,
                github_owner=owner,
                github_repo=repo,
                file_count=int(held_metadata.get("file_count", 0)),
                total_bytes=int(held_metadata.get("total_bytes", 0)),
            )
        contents = self._downloader(owner, repo, sha)
        stored = store_repository_zip(
            self.storage_dir,
            contents,
            filename=f"{owner}/{repo}",
            source="github",
            strip_common_top_level=True,
            repository_id=repository_id,
        )
        result = ImportResult(
            repository_id=str(stored["repository_id"]),
            imported_commit_sha=sha,
            github_owner=owner,
            github_repo=repo,
            file_count=int(stored["file_count"]),
            total_bytes=int(stored["total_bytes"]),
        )
        write_metadata(
            self.storage_dir,
            result.repository_id,
            {
                "github_owner": owner,
                "github_repo": repo,
                "imported_commit_sha": sha,
                "ref": None,
                "file_count": result.file_count,
                "total_bytes": result.total_bytes,
            },
        )
        return result

    def refresh_snapshot(
        self, owner: str, repo: str, repository_id: str
    ) -> ImportResult:
        """Force re-import of the latest default-branch commit.

        Used when the held snapshot is stale (new deployments merged
        since import). Resolves the exact latest SHA first and
        downloads that commit, replacing the snapshot under the same
        repository_id. If the latest SHA cannot be resolved, raises
        rather than silently keeping/labelling a stale snapshot.
        """
        sha = self._sha_resolver(owner, repo, None, token=self._settings.github_token)
        if not sha:
            raise RepositoryImportError(
                message="Could not resolve latest commit SHA for refresh."
            )
        metadata = read_metadata(self.storage_dir, repository_id) or {}
        if (
            snapshot_exists(self.storage_dir, repository_id)
            and metadata.get("imported_commit_sha") == sha
        ):
            return ImportResult(
                repository_id=repository_id,
                imported_commit_sha=sha,
                github_owner=owner,
                github_repo=repo,
                file_count=int(metadata.get("file_count", 0)),
                total_bytes=int(metadata.get("total_bytes", 0)),
            )
        contents = self._downloader(owner, repo, sha)
        stored = store_repository_zip(
            self.storage_dir,
            contents,
            filename=f"{owner}/{repo}",
            source="github",
            strip_common_top_level=True,
            repository_id=repository_id,
        )
        result = ImportResult(
            repository_id=str(stored["repository_id"]),
            imported_commit_sha=sha,
            github_owner=owner,
            github_repo=repo,
            file_count=int(stored["file_count"]),
            total_bytes=int(stored["total_bytes"]),
        )
        write_metadata(
            self.storage_dir,
            result.repository_id,
            {
                "github_owner": owner,
                "github_repo": repo,
                "imported_commit_sha": sha,
                "ref": None,
                "file_count": result.file_count,
                "total_bytes": result.total_bytes,
            },
        )
        return result
