import heapq
from typing import Self

from backend_logic.plugins.contracts import Exclusion, PluginId

from .container import Container
from .contracts import Input, Output


def _reaches(edges: dict[PluginId, set[PluginId]], start: PluginId, goal: PluginId) -> bool:
    stack = [start]
    seen = {start}
    while stack:
        current = stack.pop()
        if current == goal:
            return True
        for following in edges[current]:
            if following not in seen:
                seen.add(following)
                stack.append(following)
    return False


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        for candidate in initial.candidates:
            plugin_id = candidate.manifest.plugin_id
            if plugin_id in pipe.container.by_id or plugin_id in initial.disabled:
                raise ValueError(f"duplicate plugin candidate {plugin_id!r}")
            pipe.container.by_id[plugin_id] = candidate
        pipe.container.input = initial
        return pipe

    def _remaining(self) -> list[PluginId]:
        return sorted(pid for pid in self.container.by_id if pid not in self.container.excluded)

    def check_requirements(self) -> Self:
        """Exclude missing/incompatible requirements, then cascade to their dependents."""
        by_id = self.container.by_id
        excluded = self.container.excluded
        if self.container.input is None:
            raise RuntimeError("ordering requires input")
        disabled = self.container.input.disabled
        changed = True
        while changed:
            changed = False
            for plugin_id in self._remaining():
                for requirement in by_id[plugin_id].manifest.requires:
                    required = by_id.get(requirement.plugin_id)
                    if requirement.plugin_id in disabled:
                        excluded[plugin_id] = Exclusion(
                            "excluded_requirement",
                            f"requires {requirement.plugin_id}, which is disabled for this boot",
                        )
                    elif required is None:
                        excluded[plugin_id] = Exclusion(
                            "missing_requirement",
                            f"requires {requirement.plugin_id} {requirement.constraint.text}, "
                            "which is not active",
                        )
                    elif requirement.plugin_id in excluded:
                        excluded[plugin_id] = Exclusion(
                            "excluded_requirement",
                            f"requires {requirement.plugin_id}, which is disabled for this boot",
                        )
                    elif not requirement.constraint.satisfied_by(required.manifest.version):
                        excluded[plugin_id] = Exclusion(
                            "incompatible_requirement",
                            f"requires {requirement.plugin_id} {requirement.constraint.text}, "
                            f"active version is {required.manifest.version}",
                        )
                    else:
                        continue
                    changed = True
                    break
        return self

    def exclude_cycles(self) -> Self:
        """Plugins on a requirement cycle are excluded; plugins requiring them cascade."""
        by_id = self.container.by_id
        excluded = self.container.excluded
        remaining = self._remaining()
        edges: dict[PluginId, set[PluginId]] = {pid: set() for pid in remaining}
        for plugin_id in remaining:
            for requirement in by_id[plugin_id].manifest.requires:
                edges[requirement.plugin_id].add(plugin_id)
        on_cycle = [
            pid
            for pid in remaining
            if any(_reaches(edges, following, pid) for following in edges[pid])
        ]
        for plugin_id in on_cycle:
            excluded[plugin_id] = Exclusion(
                "dependency_cycle", "is part of a requirement cycle between active plugins"
            )
        if on_cycle:
            self.check_requirements()
        remaining_set = set(self._remaining())
        self.container.edges = {
            pid: {following for following in edges[pid] if following in remaining_set}
            for pid in remaining_set
        }
        return self

    def add_order_hints(self) -> Self:
        """Soft edges, visited in plugin-id order, that never override requirements.

        A hint naming an inactive plugin, or one that would close a cycle with the edges
        accepted so far, is ignored rather than excluding anyone.
        """
        edges = self.container.edges
        if edges is None:
            raise RuntimeError("order hints require the requirement graph")
        for plugin_id in sorted(edges):
            order = self.container.by_id[plugin_id].manifest.order
            hints = [(plugin_id, later) for later in sorted(order.before)] + [
                (earlier, plugin_id) for earlier in sorted(order.after)
            ]
            for earlier, later in hints:
                if earlier not in edges or later not in edges:
                    continue
                if not _reaches(edges, later, earlier):
                    edges[earlier].add(later)
        return self

    def sort(self) -> Self:
        """Kahn's algorithm choosing the lowest (activation rank, plugin id) when free."""
        edges = self.container.edges
        if edges is None:
            raise RuntimeError("sorting requires the plugin graph")
        by_id = self.container.by_id
        incoming: dict[PluginId, int] = dict.fromkeys(edges, 0)
        for followers in edges.values():
            for follower in followers:
                incoming[follower] += 1
        ready = [(by_id[pid].rank, pid) for pid, count in incoming.items() if count == 0]
        heapq.heapify(ready)
        ordered: list[PluginId] = []
        while ready:
            _, current = heapq.heappop(ready)
            ordered.append(current)
            for follower in edges[current]:
                incoming[follower] -= 1
                if incoming[follower] == 0:
                    heapq.heappush(ready, (by_id[follower].rank, follower))
        if len(ordered) != len(edges):
            raise RuntimeError("plugin graph still has a cycle after exclusion")
        self.container.ordered = tuple(ordered)
        return self

    def materialize(self) -> Output:
        if self.container.ordered is None:
            raise RuntimeError("ordering is incomplete")
        return Output(ordered=self.container.ordered, excluded=dict(self.container.excluded))
