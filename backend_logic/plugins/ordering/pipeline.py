import heapq
import re
from collections import deque
from itertools import pairwise
from typing import Self

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.manifest.contracts import PluginManifest, SemVer

from .container import Container
from .contracts import (
    CyclicDependencyError,
    Input,
    MissingDependencyError,
    Output,
    PluginOrderingError,
    VersionConstraintError,
)

_SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_OPERATORS: tuple[str, ...] = ("==", ">=", "<=", ">", "<", "^", "~")


def _parse_semver(raw: str) -> tuple[int, int, int]:
    match = _SEMVER_RE.fullmatch(raw)
    if match is None:
        raise VersionConstraintError(f"Malformed semver version in constraint: {raw!r}")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _parse_clause(clause: str) -> tuple[str, tuple[int, int, int]]:
    for op in _OPERATORS:
        if clause.startswith(op):
            version_part = clause[len(op) :].strip()
            if not version_part:
                raise VersionConstraintError(f"Missing version in constraint clause: {clause!r}")
            return (op, _parse_semver(version_part))
    raise VersionConstraintError(
        f"Unsupported or missing operator in constraint clause: {clause!r}"
    )


def _matches_clause(actual: tuple[int, int, int], op: str, target: tuple[int, int, int]) -> bool:
    if op == "==":
        return actual == target
    if op == ">=":
        return actual >= target
    if op == "<=":
        return actual <= target
    if op == ">":
        return actual > target
    if op == "<":
        return actual < target
    major, minor, patch = target
    if op == "^":
        if major > 0:
            upper = (major + 1, 0, 0)
        elif minor > 0:
            upper = (0, minor + 1, 0)
        else:
            upper = (0, 0, patch + 1)
        return target <= actual < upper
    if op == "~":
        upper = (major, minor + 1, 0)
        return target <= actual < upper
    raise VersionConstraintError(f"Unsupported operator: {op!r}")


def satisfies_constraint(version: SemVer, constraint: str) -> bool:
    stripped = constraint.strip()
    if not stripped:
        raise VersionConstraintError("Version constraint cannot be empty")
    raw_clauses = stripped.split(",")
    parsed_clauses: list[tuple[str, tuple[int, int, int]]] = []
    for raw_clause in raw_clauses:
        clause = raw_clause.strip()
        if not clause:
            raise VersionConstraintError(f"Empty clause in version constraint: {constraint!r}")
        parsed_clauses.append(_parse_clause(clause))

    actual = version.as_tuple()
    return all(_matches_clause(actual, op, target) for op, target in parsed_clauses)


def _is_reachable(
    adjacency: dict[PluginId, set[PluginId]],
    start: PluginId,
    target: PluginId,
) -> bool:
    if start == target:
        return True
    visited: set[PluginId] = {start}
    queue: deque[PluginId] = deque([start])
    while queue:
        current = queue.popleft()
        for neighbor in adjacency[current]:
            if neighbor == target:
                return True
            if neighbor not in visited:
                visited.add(neighbor)
                queue.append(neighbor)
    return False


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _require_input(self) -> Input:
        if self.container.input is None:
            raise PluginOrderingError("Ordering pipeline has no input")
        return self.container.input

    def validate_constraints(self) -> Self:
        initial = self._require_input()
        by_id: dict[PluginId, PluginManifest] = {}
        for manifest in initial.manifests:
            if manifest.plugin_id in by_id:
                raise PluginOrderingError(f"Duplicate plugin_id: {manifest.plugin_id!r}")
            by_id[manifest.plugin_id] = manifest

        for manifest in initial.manifests:
            for dep_id, constraint in manifest.dependencies.items():
                dep_manifest = by_id.get(dep_id)
                if dep_manifest is None:
                    raise MissingDependencyError(
                        f"Plugin {manifest.plugin_id!r} depends on missing plugin {dep_id!r}"
                    )
                if not satisfies_constraint(dep_manifest.version, constraint):
                    raise VersionConstraintError(
                        f"Plugin {manifest.plugin_id!r} requires {dep_id!r} {constraint!r}, "
                        f"found {dep_manifest.version.as_tuple()}"
                    )

        self.container.stage = "validated"
        return self

    def topological_sort(self) -> Self:
        if self.container.stage == "empty":
            self.validate_constraints()

        initial = self._require_input()
        by_id: dict[PluginId, PluginManifest] = {
            manifest.plugin_id: manifest for manifest in initial.manifests
        }

        adjacency: dict[PluginId, set[PluginId]] = {pid: set() for pid in by_id}
        in_degree: dict[PluginId, int] = dict.fromkeys(by_id, 0)

        for manifest in initial.manifests:
            for dep_id in manifest.dependencies:
                if manifest.plugin_id not in adjacency[dep_id]:
                    adjacency[dep_id].add(manifest.plugin_id)
                    in_degree[manifest.plugin_id] += 1

        present_experience: list[PluginId] = []
        seen_experience: set[PluginId] = set()
        for pid in initial.experience_order:
            if pid in by_id and pid not in seen_experience:
                seen_experience.add(pid)
                present_experience.append(pid)

        for prev_id, curr_id in pairwise(present_experience):
            if curr_id in adjacency[prev_id]:
                continue
            # Skip Experience edges that would conflict with explicit dependency ordering.
            if _is_reachable(adjacency, curr_id, prev_id):
                continue
            adjacency[prev_id].add(curr_id)
            in_degree[curr_id] += 1

        experience_rank: dict[PluginId, int] = {}
        for idx, pid in enumerate(initial.experience_order):
            experience_rank.setdefault(pid, idx)
        fallback_rank = len(initial.experience_order)

        heap: list[tuple[int, PluginId]] = []
        for pid, deg in in_degree.items():
            if deg == 0:
                heapq.heappush(heap, (experience_rank.get(pid, fallback_rank), pid))

        ordered: list[PluginManifest] = []
        while heap:
            _, current = heapq.heappop(heap)
            ordered.append(by_id[current])
            for neighbor in adjacency[current]:
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    heapq.heappush(heap, (experience_rank.get(neighbor, fallback_rank), neighbor))

        if len(ordered) != len(initial.manifests):
            raise CyclicDependencyError("Cyclic dependency detected in plugin manifests")

        self.container.ordered = tuple(ordered)
        self.container.stage = "sorted"
        return self

    def materialize(self) -> Output:
        if self.container.stage != "sorted":
            raise PluginOrderingError("Ordering pipeline has not been sorted")
        return Output(ordered=self.container.ordered)
