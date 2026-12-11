from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from backend_logic.plugins.boot.pointers.contracts import ActivationFingerprint, ActivePointer
from backend_logic.plugins.contracts import Exclusion, PluginId
from backend_logic.plugins.inject.compose.contracts import FallbackState
from backend_logic.plugins.inject.contracts import InjectionPlan
from backend_logic.plugins.inject.load.contracts import ImportBlamed
from backend_logic.plugins.package.contracts import AdmittedPackage


@dataclass(frozen=True)
class Input:
    """`data_root` exists and is absolute; `core_root` holds the `backend_logic/` and
    `backend_frontend/` this process imports (the finder refuses any other)."""

    data_root: Path
    core_root: Path


@dataclass(frozen=True)
class LoadedPlugin:
    pointer: ActivePointer
    package: AdmittedPackage


@dataclass(frozen=True)
class BootReport:
    """The process booted with this plan installed; hand it to the HTTP application.

    `loaded` is in plan order and includes frontend-only plugins (no injections).
    `fallback` is the live record of plugins whose fallback wrappers are bypassed.
    """

    fingerprint: ActivationFingerprint
    loaded: tuple[LoadedPlugin, ...]
    disabled_for_boot: Mapping[PluginId, Exclusion]
    ignored_pointer_files: tuple[str, ...]
    plan: InjectionPlan
    fallback: FallbackState


@dataclass(frozen=True)
class BootRetry:
    """An eager import raised: the blame is recorded and this process must exit with the
    boot-retry code without serving; the next boot excludes the blamed plugins."""

    fingerprint: ActivationFingerprint
    blame: ImportBlamed
    disabled_for_boot: Mapping[PluginId, Exclusion]


type Outcome = BootReport | BootRetry


def unbooted(core_root: Path) -> BootReport:
    """The report of a process that ran no plugin boot: nothing loaded, nothing disabled.

    For an application served without the boot child (the direct server entry, component
    tests); the empty fingerprint says no activation was read.
    """
    return BootReport(
        fingerprint=ActivationFingerprint(""),
        loaded=(),
        disabled_for_boot=MappingProxyType({}),
        ignored_pointer_files=(),
        plan=InjectionPlan(
            core_root=core_root,
            plugins=(),
            adds=(),
            overrides=(),
            wraps=(),
            excluded=MappingProxyType({}),
        ),
        fallback=FallbackState(),
    )
