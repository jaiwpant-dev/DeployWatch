"""Deterministic citations for investigation evidence.

Citations point at real lines in the imported snapshot: either
snippets produced by the engine repository search
(``app.engine.repository_search`` / the ``/engine/.../search``
endpoint), or, when snapshot contents are at hand, the first
definition-like lines of each evidence file. Nothing here invents a
line range; a file with no usable lines simply gets no citation, and
the investigation service treats missing citations as weaker
evidence.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

MAX_CITATIONS = 12
MAX_CITATIONS_PER_FILE = 2
_SNAPSHOT_WINDOW_LINES = 12

_DEFINITION_RE = re.compile(
    r"^\s*(?:@\w+(?:\.\w+)*\(|async\s+def\s|def\s|class\s|"
    r"export\s+(?:default\s+)?(?:function|class|const)\s|"
    r"function\s|const\s+\w+\s*=\s*(?:async\s*)?\()"
)


@dataclass(frozen=True)
class Citation:
    path: str
    start_line: int
    end_line: int

    def as_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "start_line": self.start_line,
            "end_line": self.end_line,
        }


def _field(item: Any, name: str, default: Any = None) -> Any:
    if isinstance(item, Mapping):
        return item.get(name, default)
    return getattr(item, name, default)


def _ordered_unique(
    citations: Iterable[Citation], priority_paths: list[str]
) -> list[Citation]:
    priority = {path: index for index, path in enumerate(priority_paths)}
    seen: set[tuple[str, int, int]] = set()
    per_file: dict[str, int] = {}
    kept: list[Citation] = []
    for citation in sorted(
        citations,
        key=lambda c: (
            priority.get(c.path, len(priority)),
            c.path.casefold(),
            c.start_line,
        ),
    ):
        key = (citation.path, citation.start_line, citation.end_line)
        if key in seen or per_file.get(citation.path, 0) >= MAX_CITATIONS_PER_FILE:
            continue
        seen.add(key)
        per_file[citation.path] = per_file.get(citation.path, 0) + 1
        kept.append(citation)
        if len(kept) >= MAX_CITATIONS:
            break
    return kept


def citations_from_snippets(
    snippets: Iterable[Any],
    priority_paths: Iterable[str],
) -> list[Citation]:
    """Citations from engine search snippets, evidence files only.

    ``snippets`` are ``CodeSnippet`` objects or dicts with
    ``path``/``start_line``/``end_line``. Snippets outside
    ``priority_paths`` (changed + affected files) are dropped so every
    citation supports the deterministic evidence actually reported.
    """
    priority = list(dict.fromkeys(priority_paths))
    allowed = set(priority)
    found: list[Citation] = []
    for snippet in snippets:
        path = _field(snippet, "path")
        start = _field(snippet, "start_line")
        end = _field(snippet, "end_line")
        if path not in allowed:
            continue
        if not isinstance(start, int) or not isinstance(end, int):
            continue
        if start < 1 or end < start:
            continue
        found.append(Citation(path=path, start_line=start, end_line=end))
    return _ordered_unique(found, priority)


def citations_from_snapshot(
    file_contents: Mapping[str, str],
    priority_paths: Iterable[str],
) -> list[Citation]:
    """Citations from snapshot contents when no search snippets exist.

    For each evidence file present in the snapshot, cite a window
    around its first definition-like line (route/def/class/export),
    falling back to its first non-empty lines. Deleted or unreadable
    files get no citation.
    """
    priority = list(dict.fromkeys(priority_paths))
    found: list[Citation] = []
    for path in priority:
        content = file_contents.get(path)
        if not content:
            continue
        lines = content.splitlines()
        if not lines:
            continue
        anchor = next(
            (
                index
                for index, line in enumerate(lines, start=1)
                if _DEFINITION_RE.match(line)
            ),
            next(
                (index for index, line in enumerate(lines, start=1) if line.strip()),
                1,
            ),
        )
        start = max(1, anchor - 2)
        end = min(len(lines), start + _SNAPSHOT_WINDOW_LINES - 1)
        found.append(Citation(path=path, start_line=start, end_line=end))
    return _ordered_unique(found, priority)
