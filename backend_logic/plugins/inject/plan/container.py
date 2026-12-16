from dataclasses import dataclass, field

from backend_logic.plugins.contracts import Exclusion, PluginId
from backend_logic.plugins.inject.contracts import OverrideLayer, PlannedAdd, WrapLayer
from backend_logic.plugins.package.contracts import AdmittedPackage, ModuleName, Namespace

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    accepted: list[AdmittedPackage] = field(default_factory=list)
    excluded: dict[PluginId, Exclusion] = field(default_factory=dict)
    # Transitive requirements of each accepted plugin.
    closures: dict[PluginId, frozenset[PluginId]] = field(default_factory=dict)
    namespaces: dict[Namespace, PluginId] = field(default_factory=dict)
    adds: dict[ModuleName, PlannedAdd] = field(default_factory=dict)
    overrides: dict[ModuleName, list[OverrideLayer]] = field(default_factory=dict)
    wraps: dict[ModuleName, list[WrapLayer]] = field(default_factory=dict)
    planned: bool = False
