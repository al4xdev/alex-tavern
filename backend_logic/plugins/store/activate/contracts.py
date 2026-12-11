from dataclasses import dataclass

from backend_logic.plugins.boot.pointers.contracts import ActivePointer
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.package.contracts import Sha256Digest
from backend_logic.plugins.package.version import SemVer
from backend_logic.plugins.store.contracts import Applied


@dataclass(frozen=True)
class Input:
    """Activate the newest cached installation matching the given fields."""

    plugin_id: PluginId
    version: SemVer | None
    sha256: Sha256Digest | None


@dataclass(frozen=True)
class Activated:
    pointer: ActivePointer
    applied: Applied
