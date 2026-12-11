from dataclasses import dataclass

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.package.contracts import Sha256Digest
from backend_logic.plugins.package.version import SemVer
from backend_logic.plugins.store.activate.contracts import Activated
from backend_logic.plugins.store.contracts import Installed


@dataclass(frozen=True)
class Input:
    """The exact reviewed release (from the inventory's curated candidate)."""

    plugin_id: PluginId
    version: SemVer
    sha256: Sha256Digest


@dataclass(frozen=True)
class Updated:
    """`installed` is None when the release was already cached."""

    installed: Installed | None
    activated: Activated
