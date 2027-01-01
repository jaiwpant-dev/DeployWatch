"""Changed files between two commits, via the GitHub compare API.

Deterministic evidence for investigation: which files the suspected
deployment changed relative to the previous deployment. This module
only reads GitHub metadata; it never executes imported code.

Truncation honesty: the GitHub compare endpoint returns at most
``GITHUB_COMPARE_FILE_LIMIT`` files and offers no pagination for the
file list, so a response at the limit is marked ``truncated`` (the
list may be incomplete) instead of pretending to be complete. Callers
must treat truncated evidence as weaker (the investigation service
caps confidence at ``medium``).
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

GITHUB_API_TIMEOUT_SECONDS = 15.0
# Documented GitHub compare API cap on the returned ``files`` list.
GITHUB_COMPARE_FILE_LIMIT = 300

_OWNER_REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9])?$")
# Commit SHAs (full or abbreviated) and simple refs; no URL trickery.
_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")


class CompareError(Exception):
    """Compare lookup failed; carries an HTTP status and stable code."""

    status_code = 502
    code = "compare_failed"
    message = "Could not compare the deployment commits on GitHub."

    def __init__(
        self,
        message: str | None = None,
        *,
        status_code: int | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message or self.message)
        if message:
            self.message = message
        if status_code is not None:
            self.status_code = status_code
        if code:
            self.code = code


@dataclass(frozen=True)
class ChangedFile:
    path: str
    status: str  # added | modified | removed | renamed | copied | changed
    previous_path: str | None = None
    additions: int = 0
    deletions: int = 0
    changes: int = 0


@dataclass(frozen=True)
class CompareResult:
    base_sha: str
    head_sha: str
    status: str  # ahead | behind | diverged | identical
    ahead_by: int = 0
    behind_by: int = 0
    total_commits: int = 0
    files: tuple[ChangedFile, ...] = field(default_factory=tuple)
    truncated: bool = False

    @property
    def changed_paths(self) -> list[str]:
        return [changed.path for changed in self.files]


def _validate_owner_repo(owner: str, repo: str) -> None:
    if not _OWNER_REPO_RE.fullmatch(owner or "") or not _OWNER_REPO_RE.fullmatch(
        repo or ""
    ):
        raise CompareError(
            "Invalid GitHub owner or repository name.",
            status_code=422,
            code="invalid_github_repository",
        )


def _validate_ref(ref: str, label: str) -> str:
    cleaned = (ref or "").strip()
    if (
        not cleaned
        or ".." in cleaned
        or cleaned.startswith(("/", "."))
        or not _REF_RE.fullmatch(cleaned)
    ):
        raise CompareError(
            f"Invalid {label} commit reference.",
            status_code=422,
            code="invalid_compare_ref",
        )
    return cleaned


def parse_compare_payload(
    payload: object, *, base_sha: str, head_sha: str
) -> CompareResult:
    """Parse a GitHub compare response body into a ``CompareResult``."""
    if not isinstance(payload, dict):
        raise CompareError("GitHub returned an unexpected compare response.")
    raw_files = payload.get("files")
    if raw_files is None:
        raw_files = []
    if not isinstance(raw_files, list):
        raise CompareError("GitHub returned an unexpected compare response.")

    files: list[ChangedFile] = []
    for entry in raw_files:
        if not isinstance(entry, dict):
            continue
        path = entry.get("filename")
        if not isinstance(path, str) or not path:
            continue
        previous = entry.get("previous_filename")
        files.append(
            ChangedFile(
                path=path,
                status=str(entry.get("status") or "modified"),
                previous_path=previous if isinstance(previous, str) else None,
                additions=int(entry.get("additions") or 0),
                deletions=int(entry.get("deletions") or 0),
                changes=int(entry.get("changes") or 0),
            )
        )

    def _count(key: str) -> int:
        value = payload.get(key)
        return int(value) if isinstance(value, int) else 0

    return CompareResult(
        base_sha=base_sha,
        head_sha=head_sha,
        status=str(payload.get("status") or "unknown"),
        ahead_by=_count("ahead_by"),
        behind_by=_count("behind_by"),
        total_commits=_count("total_commits"),
        files=tuple(files),
        # At the API cap the list may be incomplete; say so.
        truncated=len(raw_files) >= GITHUB_COMPARE_FILE_LIMIT,
    )


def fetch_compare(
    owner: str,
    repo: str,
    base_sha: str,
    head_sha: str,
    *,
    token: str | None = None,
    opener: Callable = urlopen,
    timeout: float = GITHUB_API_TIMEOUT_SECONDS,
) -> CompareResult:
    """Changed files for ``base_sha...head_sha`` from the GitHub API.

    ``token`` defaults to the ``GITHUB_TOKEN`` environment variable
    (name only in repo; the value lives in the hosting environment).
    ``opener`` is injectable for tests. Raises ``CompareError`` with a
    safe message on any failure; never returns a partial result as if
    it were complete.
    """
    _validate_owner_repo(owner, repo)
    base = _validate_ref(base_sha, "base")
    head = _validate_ref(head_sha, "head")
    effective_token = token if token is not None else os.environ.get("GITHUB_TOKEN")
    url = (
        f"https://api.github.com/repos/{quote(owner)}/{quote(repo)}"
        f"/compare/{quote(base, safe='')}...{quote(head, safe='')}"
    )
    request = Request(
        url,
        headers={
            "User-Agent": "DeployWatch-Investigation/0.1",
            "Accept": "application/vnd.github+json",
            **(
                {"Authorization": f"Bearer {effective_token}"}
                if effective_token
                else {}
            ),
        },
    )
    try:
        with opener(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        if exc.code == 404:
            raise CompareError(
                "GitHub could not find the repository or one of the "
                "deployment commits to compare.",
                status_code=404,
                code="compare_not_found",
            ) from None
        if exc.code in (403, 429):
            raise CompareError(
                "GitHub rate limit hit while comparing deployment "
                "commits. Wait a few minutes and try again.",
                status_code=429,
                code="compare_rate_limited",
            ) from None
        raise CompareError(
            f"GitHub refused the compare request (HTTP {exc.code})."
        ) from None
    except (URLError, TimeoutError, OSError):
        raise CompareError(
            "Could not reach GitHub to compare the deployment commits. Try again."
        ) from None
    except ValueError:
        raise CompareError("GitHub returned an unreadable compare response.") from None
    return parse_compare_payload(payload, base_sha=base, head_sha=head)


def parse_commits_payload(payload: object) -> list[dict]:
    if not isinstance(payload, list):
        raise CompareError("GitHub returned an unexpected commits response.")
    commits = []
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        sha = entry.get("sha")
        if not isinstance(sha, str) or not sha:
            continue
        commit = entry.get("commit")
        commit = commit if isinstance(commit, dict) else {}
        author = commit.get("author")
        author = author if isinstance(author, dict) else {}
        message = str(commit.get("message") or "")
        login = entry.get("author")
        login = login.get("login") if isinstance(login, dict) else None
        commits.append(
            {
                "sha": sha,
                "message": message.splitlines()[0] if message else "",
                "author": author.get("name") or login,
                "date": author.get("date"),
                "url": entry.get("html_url"),
            }
        )
    return commits


def fetch_commits(
    owner: str,
    repo: str,
    *,
    limit: int = 10,
    opener: Callable = urlopen,
    timeout: float = GITHUB_API_TIMEOUT_SECONDS,
) -> list[dict]:
    _validate_owner_repo(owner, repo)
    limit = max(1, min(limit, 30))
    url = (
        f"https://api.github.com/repos/{quote(owner)}/{quote(repo)}"
        f"/commits?per_page={limit}"
    )
    request = Request(
        url,
        headers={
            "User-Agent": "DeployWatch-Investigation/0.1",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with opener(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        rate_limited = exc.code in (403, 429)
        raise CompareError(
            f"GitHub refused the commits request (HTTP {exc.code}).",
            status_code=429 if rate_limited else 502,
            code="commits_rate_limited" if rate_limited else "commits_failed",
        ) from None
    except (URLError, TimeoutError, OSError):
        raise CompareError(
            "Could not reach GitHub for recent commits."
        ) from None
    except ValueError:
        raise CompareError(
            "GitHub returned an unreadable commits response."
        ) from None
    return parse_commits_payload(payload)
