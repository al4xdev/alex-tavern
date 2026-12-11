"""One injection plan, applied by the runtime finder and by the workspace projection.

Paths in a plan are absolute. Layers are in plan order: for overrides a later layer's module
wins; for wraps the first layer is innermost (closest to the core run).

Both projections read the same derived facts from the plan (`PlannedOverride.winners`,
`WrapLayer.module_basename`), so neither re-derives precedence on its own.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from backend_logic.plugins.contracts import Exclusion, PluginId
from backend_logic.plugins.package.contracts import AdmittedPackage, ModuleName, Namespace, OnError
from backend_logic.storage.files import JsonValue


class EventSink(Protocol):
    """Plugin journal port; implementations redact details before persisting them."""

    def event(self, plugin_id: PluginId, name: str, details: Mapping[str, JsonValue]) -> None: ...


@dataclass(frozen=True)
class PlannedAdd:
    target: ModuleName
    plugin_id: PluginId
    directory: Path


@dataclass(frozen=True)
class OverrideLayer:
    plugin_id: PluginId
    directory: Path
    modules: tuple[str, ...]


@dataclass(frozen=True)
class PlannedOverride:
    target: ModuleName
    layers: tuple[OverrideLayer, ...]

    def winners(self) -> dict[str, Path]:
        """Module name (without `.py`) to the file that provides it: the last layer wins.

        A dependent plugin is always later in plan order than what it requires, so this is
        also "the dependent's file wins" (plugins2.md section 3).
        """
        files: dict[str, Path] = {}
        for layer in self.layers:
            for module in layer.modules:
                files[module] = layer.directory / f"{module}.py"
        return files


@dataclass(frozen=True)
class WrapLayer:
    plugin_id: PluginId
    namespace: Namespace
    wrap_file: Path
    on_error: OnError

    @property
    def module_basename(self) -> str:
        """Generated module name inside the target package, at runtime and on disk."""
        return f"run__wrap__{self.namespace}"


@dataclass(frozen=True)
class PlannedWrap:
    target: ModuleName
    layers: tuple[WrapLayer, ...]


@dataclass(frozen=True)
class InjectionPlan:
    """`plugins` are the accepted packages in plan order; `excluded` the ones planning refused.

    `core_root` holds the core applications the plan was checked against.
    """

    core_root: Path
    plugins: tuple[AdmittedPackage, ...]
    adds: tuple[PlannedAdd, ...]
    overrides: tuple[PlannedOverride, ...]
    wraps: tuple[PlannedWrap, ...]
    excluded: Mapping[PluginId, Exclusion]


class InjectionInstallError(RuntimeError):
    """The plan cannot be installed into this process (already imported or wrong core)."""


class WrapContractError(Exception):
    """A plugin's wrapper does not honor the wrap contract; the plugin must fail boot."""

    def __init__(self, plugin_id: PluginId, target: ModuleName, reason: str) -> None:
        super().__init__(f"{plugin_id} cannot wrap {target}.run: {reason}")
        self.plugin_id = plugin_id
        self.target = target
        self.reason = reason
