"""Snapshot storage for imported repositories.

Lifted from CodeSense ``backend/app/main.py`` without behaviour change:
ZIP members are fully validated before anything is written, dependency
folders and secret files are excluded, and imported code is only ever
read as data, never executed. Snapshots live under a configurable root
(``ENGINE_STORAGE_DIR``, default ``backend/data/imports/``) because
free-tier hosting storage is ephemeral; callers re-import on demand
from the stored commit SHA when a snapshot is missing.
"""

from __future__ import annotations

import json
import re
import shutil
import stat
import tempfile
import uuid
import zipfile
from io import BytesIO
from pathlib import Path, PurePosixPath

from app.engine.errors import RepositoryImportError, RepositoryNotFoundError

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_ZIP_ENTRIES = 4_000
MAX_FILES = 2_000
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_EXTRACTED_BYTES = 50 * 1024 * 1024
MAX_SEARCH_MATCHES = 500
GITHUB_DOWNLOAD_TIMEOUT_SECONDS = 30
# Dependency folders and secret files are never useful for code analysis, and
# including them was the classic way a demo ZIP blew past the size limits.
IGNORED_DIRECTORIES = {"node_modules", ".venv", "venv", "__pycache__", ".git"}
IGNORED_FILENAMES = {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"}


def repository_path(root_dir: Path, repository_id: str) -> Path:
    try:
        canonical_id = str(uuid.UUID(repository_id))
    except (ValueError, AttributeError):
        raise RepositoryNotFoundError from None
    root = root_dir.resolve()
    repository = (root / canonical_id).resolve()
    if repository.parent != root or not repository.is_dir():
        raise RepositoryNotFoundError
    return repository


def _mb(byte_count: int) -> str:
    return f"{byte_count // (1024 * 1024)} MB"


def _is_ignored_path(relative: PurePosixPath) -> bool:
    parts = [part.casefold() for part in relative.parts]
    if any(part in IGNORED_DIRECTORIES for part in parts[:-1]):
        return True
    filename = parts[-1] if parts else ""
    if filename in IGNORED_FILENAMES or filename.endswith((".pem", ".key")):
        return True
    # Real .env files hold secrets; examples/templates are safe and useful.
    return filename == ".env" or (
        filename.startswith(".env.")
        and not filename.endswith((".example", ".sample", ".template"))
    )


def _safe_member_path(member_name: str) -> PurePosixPath:
    normalized = member_name.replace("\\", "/")
    if (
        not normalized
        or normalized.startswith("/")
        or re.match(r"^[a-zA-Z]:", normalized)
        or "\x00" in normalized
    ):
        raise RepositoryImportError(
            status_code=400, message="ZIP contains an unsafe path"
        )

    path = PurePosixPath(normalized)
    if (
        not path.parts
        or any(part in ("", ".", "..") for part in path.parts)
        or any(":" in part for part in path.parts)
    ):
        raise RepositoryImportError(
            status_code=400, message="ZIP contains an unsafe path"
        )
    reserved_names = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{n}" for n in range(1, 10)),
        *(f"LPT{n}" for n in range(1, 10)),
    }
    for part in path.parts:
        stem = part.split(".", 1)[0].rstrip(" .").upper()
        if (
            part.endswith((" ", "."))
            or any(ord(character) < 32 or character in '<>"|?*' for character in part)
            or stem in reserved_names
        ):
            raise RepositoryImportError(
                status_code=400, message="ZIP contains a path that is unsafe on Windows"
            )
    return path


def extract_zip(
    contents: bytes, destination: Path, *, strip_common_top_level: bool = False
) -> tuple[int, int]:
    try:
        archive = zipfile.ZipFile(BytesIO(contents))
    except (zipfile.BadZipFile, OSError):
        raise RepositoryImportError(
            status_code=400,
            message=(
                "Upload must be a valid ZIP file. If this is a GitHub "
                "repository, paste its URL in the GitHub box instead."
            ),
        ) from None

    try:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise RepositoryImportError(
                status_code=413,
                message=(
                    f"ZIP may contain at most {MAX_ZIP_ENTRIES:,} entries "
                    f"(this one has {len(infos):,}). Remove node_modules/.venv "
                    "and zip the project again."
                ),
            )

        total_size = 0
        validated: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
        seen: set[str] = set()
        for info in infos:
            relative = _safe_member_path(
                info.filename.rstrip("/\\") if info.is_dir() else info.filename
            )
            mode = info.external_attr >> 16
            file_type = stat.S_IFMT(mode)
            if stat.S_ISLNK(mode) or (
                file_type and file_type not in (stat.S_IFREG, stat.S_IFDIR)
            ):
                raise RepositoryImportError(
                    status_code=400,
                    message="ZIP may contain regular files and directories only",
                )
            if info.flag_bits & 0x1:
                raise RepositoryImportError(
                    status_code=400, message="Encrypted ZIP entries are not supported"
                )
            key = relative.as_posix().casefold()
            if key in seen:
                raise RepositoryImportError(
                    status_code=400, message="ZIP contains duplicate paths"
                )
            seen.add(key)
            if info.is_dir() or _is_ignored_path(relative):
                continue
            if len(validated) >= MAX_FILES:
                raise RepositoryImportError(
                    status_code=413,
                    message=(
                        f"Repository may contain at most {MAX_FILES:,} files "
                        "after excluding node_modules/.venv."
                    ),
                )
            if info.file_size > MAX_FILE_BYTES:
                raise RepositoryImportError(
                    status_code=413,
                    message=(
                        f"File '{relative.as_posix()[:120]}' is larger than "
                        f"the {_mb(MAX_FILE_BYTES)} per-file limit."
                    ),
                )
            total_size += info.file_size
            if total_size > MAX_EXTRACTED_BYTES:
                raise RepositoryImportError(
                    status_code=413,
                    message=(
                        f"Extracted repository must be at most "
                        f"{_mb(MAX_EXTRACTED_BYTES)}."
                    ),
                )
            validated.append((info, relative))

        if (
            strip_common_top_level
            and validated
            and all(len(relative.parts) > 1 for _, relative in validated)
        ):
            top_levels = {relative.parts[0] for _, relative in validated}
            if len(top_levels) == 1:
                validated = [
                    (info, PurePosixPath(*relative.parts[1:]))
                    for info, relative in validated
                ]

        file_keys = {relative.as_posix().casefold() for _, relative in validated}
        for _, relative in validated:
            for index in range(1, len(relative.parts)):
                parent_key = (
                    PurePosixPath(*relative.parts[:index]).as_posix().casefold()
                )
                if parent_key in file_keys:
                    raise RepositoryImportError(
                        status_code=400,
                        message="ZIP file paths conflict with a parent file",
                    )

        # Do not write until every ZIP member has passed validation.
        for info, relative in validated:
            target = destination.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with archive.open(info, "r") as source, target.open("xb") as output:
                while chunk := source.read(64 * 1024):
                    written += len(chunk)
                    if written > MAX_FILE_BYTES or written > info.file_size:
                        raise RepositoryImportError(
                            status_code=413,
                            message="ZIP entry exceeded its declared size",
                        )
                    output.write(chunk)
            if written != info.file_size:
                raise RepositoryImportError(
                    status_code=400, message="ZIP entry size did not match its metadata"
                )

        return len(validated), total_size
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
        raise RepositoryImportError(
            status_code=400, message="ZIP could not be read"
        ) from None
    finally:
        archive.close()


def store_repository_zip(
    root_dir: Path,
    contents: bytes,
    *,
    filename: str,
    source: str,
    strip_common_top_level: bool = False,
    repository_id: str | None = None,
) -> dict[str, object]:
    if len(contents) > MAX_UPLOAD_BYTES:
        raise RepositoryImportError(
            status_code=413,
            message=(
                f"Repository ZIP must be at most {_mb(MAX_UPLOAD_BYTES)}. "
                "Remove node_modules/.venv and try again."
            ),
        )

    root_dir.mkdir(parents=True, exist_ok=True)
    repository_id = repository_id or str(uuid.uuid4())
    staging = Path(tempfile.mkdtemp(prefix="upload-", dir=root_dir))
    try:
        file_count, total_bytes = extract_zip(
            contents, staging, strip_common_top_level=strip_common_top_level
        )
        destination = root_dir / repository_id
        if destination.exists():
            shutil.rmtree(destination)
        staging.replace(destination)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    return {
        "repository_id": repository_id,
        "filename": filename,
        "source": source,
        "file_count": file_count,
        "total_bytes": total_bytes,
    }


_MAP_CONTENT_MAX_FILE_BYTES = 512 * 1024
_MAP_CONTENT_MAX_TOTAL_BYTES = 8 * 1024 * 1024
_MAP_BINARY_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".zip",
    ".gz",
    ".tar",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".mp3",
    ".mp4",
    ".traineddata",
    ".bin",
    ".exe",
    ".dll",
    ".so",
    ".pyc",
}


def read_map_contents(root: Path, file_paths: list[str]) -> dict[str, str]:
    """Read text contents for dependency extraction, skipping binary,
    oversized, and secret files. Imported code is read as data only."""
    contents: dict[str, str] = {}
    total = 0
    for relative in file_paths:
        pure = PurePosixPath(relative)
        name = pure.name.casefold()
        if pure.suffix.casefold() in _MAP_BINARY_EXTENSIONS:
            continue
        if name == ".env" or name.endswith((".pem", ".key")):
            continue
        path = root / relative
        try:
            size = path.stat().st_size
            if size > _MAP_CONTENT_MAX_FILE_BYTES:
                continue
            if total + size > _MAP_CONTENT_MAX_TOTAL_BYTES:
                break
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw:
            continue
        total += size
        contents[relative] = raw.decode("utf-8", errors="ignore")
    return contents


def snapshot_exists(root_dir: Path, repository_id: str) -> bool:
    try:
        repository_path(root_dir, repository_id)
    except RepositoryNotFoundError:
        return False
    return True


def list_repository_files(root: Path) -> list[dict[str, object]]:
    files = [
        {"path": path.relative_to(root).as_posix(), "size_bytes": path.stat().st_size}
        for path in root.rglob("*")
        if path.is_file() and not path.is_symlink()
    ]
    files.sort(key=lambda item: str(item["path"]).casefold())
    return files


def write_metadata(root_dir: Path, repository_id: str, metadata: dict) -> None:
    """Sidecar JSON next to the snapshot (never inside it, so the map
    only ever sees repository files)."""
    root_dir.mkdir(parents=True, exist_ok=True)
    (root_dir / f"{repository_id}.json").write_text(
        json.dumps(metadata, indent=2), encoding="utf-8"
    )


def read_metadata(root_dir: Path, repository_id: str) -> dict | None:
    try:
        canonical_id = str(uuid.UUID(repository_id))
    except (ValueError, AttributeError):
        return None
    path = root_dir / f"{canonical_id}.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None
