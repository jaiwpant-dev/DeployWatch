"""Map changed files to affected modules on the engine flow graph.

The graph comes from ``app.engine.repository_map.build_repository_map``
(nodes = files, edges = source uses/calls target). Affected modules
are deterministic evidence, not blame: the changed file itself (when
it is in the snapshot graph) plus its direct importers/dependents,
each with a plain reason. Only direct dependents are claimed; deeper
transitive impact is left to the Phase 3 explanation, which must cite
evidence rather than guess.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from app.investigation.compare import ChangedFile

# Edge kind -> how a dependent relates to the changed file it points at.
_REASON_BY_EDGE_KIND = {
    "import": "imports changed file {path}",
    "api": "calls routes defined in changed file {path}",
    "schema": "uses schema from changed file {path}",
    "tests": "tests changed file {path}",
    "deploy": "deployment config references changed file {path}",
    "external": "depends on changed file {path}",
}

# Basenames that usually sit on the request path; check these first.
_ENTRYPOINT_NAMES = {
    "main.py",
    "app.py",
    "server.py",
    "routes.py",
    "api.py",
    "main.tsx",
    "main.ts",
    "main.jsx",
    "main.js",
    "index.tsx",
    "index.ts",
    "index.jsx",
    "index.js",
    "index.html",
    "app.tsx",
    "app.jsx",
}
_ENTRYPOINT_KINDS = {"backend", "frontend"}


@dataclass(frozen=True)
class AffectedModule:
    path: str
    reason: str

    def as_dict(self) -> dict[str, str]:
        return {"path": self.path, "reason": self.reason}


def _field(item: Any, name: str, default: Any = "") -> Any:
    if isinstance(item, Mapping):
        return item.get(name, default)
    return getattr(item, name, default)


def _changed_paths(
    changed: Iterable[str | ChangedFile],
) -> list[tuple[str, str | None]]:
    """(path, previous_path) pairs, deduplicated, order preserved."""
    seen: dict[str, str | None] = {}
    for item in changed:
        if isinstance(item, ChangedFile):
            seen.setdefault(item.path, item.previous_path)
        elif isinstance(item, str) and item:
            seen.setdefault(item, None)
    return list(seen.items())


def affected_modules(
    changed: Iterable[str | ChangedFile],
    nodes: Iterable[Any],
    edges: Iterable[Any],
) -> list[AffectedModule]:
    """Changed files in the graph plus their direct dependents.

    ``nodes``/``edges`` accept engine ``FlowNode``/``FlowEdge`` objects
    or plain dicts with the same fields. Aggregated/external graph
    nodes (ids starting ``group:``/``external:``) are not file modules
    and are never reported as affected. A changed file missing from
    the graph (deleted, or collapsed by graph aggregation) contributes
    only its dependents, if any; with no graph evidence at all the
    result is empty and the caller must not claim a mapping.
    """
    node_paths: dict[str, str] = {}  # node id -> file path
    for node in nodes:
        node_id = str(_field(node, "id"))
        path = str(_field(node, "path"))
        if node_id.startswith(("group:", "external:")):
            continue
        if path:
            node_paths[node_id] = path
    path_to_id = {path: node_id for node_id, path in node_paths.items()}

    dependents: dict[str, list[tuple[str, str]]] = {}
    for edge in edges:
        source = str(_field(edge, "source"))
        target = str(_field(edge, "target"))
        kind = str(_field(edge, "kind", "import"))
        if source in node_paths and target in node_paths:
            dependents.setdefault(target, []).append((source, kind))

    affected: dict[str, str] = {}
    for path, previous_path in _changed_paths(changed):
        # A rename affects dependents of the old path too.
        for candidate in (path, previous_path):
            if not candidate:
                continue
            node_id = path_to_id.get(candidate)
            if node_id is None:
                continue
            if candidate == path:
                affected.setdefault(path, "changed in the suspected deployment")
            for source_id, kind in dependents.get(node_id, []):
                source_path = node_paths[source_id]
                if source_path == path:
                    continue
                template = _REASON_BY_EDGE_KIND.get(
                    kind, _REASON_BY_EDGE_KIND["import"]
                )
                affected.setdefault(source_path, template.format(path=candidate))

    # Changed files first (in compare order), then dependents by path.
    changed_order = [path for path, _ in _changed_paths(changed)]
    ordered = [path for path in changed_order if path in affected]
    ordered += sorted(
        (path for path in affected if path not in changed_order),
        key=str.casefold,
    )
    return [AffectedModule(path=path, reason=affected[path]) for path in ordered]


def check_first(
    changed: Iterable[str | ChangedFile],
    nodes: Iterable[Any],
    edges: Iterable[Any],
    *,
    limit: int = 10,
) -> list[str]:
    """Changed files ordered by where a human should look first.

    Entrypoint/route files first, then the most-connected files on the
    graph (degree = incoming + outgoing edges), then path order for
    determinism. Files absent from the graph keep degree zero.
    """
    paths = [path for path, _ in _changed_paths(changed)]
    node_list = list(nodes)
    kind_by_path = {
        str(_field(node, "path")): str(_field(node, "kind", "other"))
        for node in node_list
        if _field(node, "path")
    }
    id_by_path = {
        str(_field(node, "path")): str(_field(node, "id"))
        for node in node_list
        if _field(node, "path")
    }
    degree: Counter[str] = Counter()
    for edge in edges:
        degree[str(_field(edge, "source"))] += 1
        degree[str(_field(edge, "target"))] += 1

    def sort_key(path: str) -> tuple[int, int, str]:
        name = PurePosixPath(path).name.casefold()
        # Route/API files define the failing surface, so they outrank
        # plain entrypoints; both outrank ordinary modules.
        if name.startswith(("route", "api")):
            rank = 0
        elif name in _ENTRYPOINT_NAMES or (
            kind_by_path.get(path) in _ENTRYPOINT_KINDS
            and name.startswith(("main", "app", "index"))
        ):
            rank = 1
        else:
            rank = 2
        return (
            rank,
            -degree.get(id_by_path.get(path, path), 0),
            path.casefold(),
        )

    return sorted(paths, key=sort_key)[:limit]
