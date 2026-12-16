from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.boot.contracts import BootReport, LoadedPlugin
from backend_logic.plugins.contracts import Exclusion, PluginId
from backend_logic.plugins.store.contracts import InventoryEntry


@dataclass(frozen=True)
class Input:
    """What this process booted with, and the bundled catalog it offers."""

    boot: BootReport
    catalog_root: Path


@dataclass(frozen=True)
class Status:
    """The persisted inventory (what the next boot will see) next to what this process loaded
    and disabled at its own boot; the two differ until a restart applies pending changes."""

    inventory: tuple[InventoryEntry, ...]
    loaded: tuple[LoadedPlugin, ...]
    disabled_for_boot: Mapping[PluginId, Exclusion]
