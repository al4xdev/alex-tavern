from dataclasses import dataclass

from backend_logic.plugins.catalog.contracts import Release
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.store.contracts import Installation, InventoryEntry

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    cached: dict[PluginId, list[Installation]] | None = None
    releases: dict[PluginId, list[Release]] | None = None
    entries: tuple[InventoryEntry, ...] | None = None
