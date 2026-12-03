from dataclasses import dataclass

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.manifest.contracts import PluginManifest


class PluginOrderingError(ValueError):
    pass


class MissingDependencyError(PluginOrderingError):
    pass


class VersionConstraintError(PluginOrderingError):
    pass


class CyclicDependencyError(PluginOrderingError):
    pass


@dataclass(frozen=True, repr=False)
class Input:
    manifests: tuple[PluginManifest, ...]
    experience_order: tuple[PluginId, ...] = ()


@dataclass(frozen=True, repr=False)
class Output:
    ordered: tuple[PluginManifest, ...]
