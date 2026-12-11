from dataclasses import dataclass

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.package.contracts import Sha256Digest
from backend_logic.plugins.package.version import SemVer
from backend_logic.plugins.store.contracts import InstallationKey


@dataclass(frozen=True)
class Input:
    """One cached package; `in_use` are the packages the running process loaded at boot."""

    plugin_id: PluginId
    version: SemVer
    sha256: Sha256Digest
    in_use: frozenset[InstallationKey]


@dataclass(frozen=True)
class Uninstalled:
    plugin_id: PluginId
    version: SemVer
    sha256: Sha256Digest
