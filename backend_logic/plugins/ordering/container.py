from dataclasses import dataclass, field

from backend_logic.plugins.contracts import Exclusion, PluginId

from .contracts import Candidate, Input


@dataclass
class Container:
    input: Input | None = None
    by_id: dict[PluginId, Candidate] = field(default_factory=dict)
    excluded: dict[PluginId, Exclusion] = field(default_factory=dict)
    # Directed edges "key precedes each value" among the plugins that are still candidates.
    edges: dict[PluginId, set[PluginId]] | None = None
    ordered: tuple[PluginId, ...] | None = None
