"""A plugins root as a search path: each `requires` entry is found there by plugin id.

Development has no activation pointers, so the plugins root (default `<repo>/plugins`)
plays their role: every immediate subdirectory except `experiences/` is a candidate package.
Packages are admitted with the platform admission; a directory that fails admission is
reported only when a requirement could not be found, since it may be the missing one.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.package.admit.run import run as admit
from backend_logic.plugins.package.contracts import AdmittedPackage, PackageError, Requirement


def plugin_directories(plugins_root: Path) -> tuple[Path, ...]:
    """Candidate package directories under the root, sorted; absolute, links not resolved."""
    if not plugins_root.is_dir():
        return ()
    return tuple(
        sorted(
            child.absolute()
            for child in plugins_root.iterdir()
            if child.is_dir()
            and child.name not in ("experiences", "__pycache__")
            and not child.name.startswith(".")
        )
    )


@dataclass(frozen=True)
class AdmissionFailure:
    directory: Path
    reason: str


@dataclass(frozen=True)
class PluginIndex:
    root: Path
    packages: Mapping[PluginId, tuple[AdmittedPackage, ...]]
    failures: tuple[AdmissionFailure, ...]


def index_plugins(plugins_root: Path, *, exclude: Path) -> PluginIndex:
    """Admit every candidate directory except `exclude` (the plugin being worked on)."""
    packages: dict[PluginId, list[AdmittedPackage]] = {}
    failures: list[AdmissionFailure] = []
    for directory in plugin_directories(plugins_root):
        if directory == exclude:
            continue
        try:
            package = admit(directory)
        except PackageError as error:
            failures.append(AdmissionFailure(directory, str(error)))
            continue
        packages.setdefault(package.manifest.plugin_id, []).append(package)
    return PluginIndex(
        root=plugins_root,
        packages={plugin_id: tuple(found) for plugin_id, found in packages.items()},
        failures=tuple(failures),
    )


@dataclass(frozen=True)
class Resolution:
    """`packages`: every required plugin found, transitively, in discovery order.

    A found package whose version does not satisfy a constraint is still included (with a
    problem), so ordering reports the platform's own `incompatible_requirement` exclusion.
    """

    packages: tuple[AdmittedPackage, ...]
    problems: tuple[str, ...]


def _not_found(requirer: PluginId, requirement: Requirement, index: PluginIndex) -> str:
    text = (
        f"{requirer} requires {requirement.plugin_id} {requirement.constraint.text}: "
        f"no plugin with that id under {index.root}"
    )
    if index.failures:
        failed = "; ".join(f"{item.directory.name}/: {item.reason}" for item in index.failures)
        text += f" (directories that failed admission there: {failed})"
    return text


def resolve(package: AdmittedPackage, index: PluginIndex) -> Resolution:
    own_id = package.manifest.plugin_id
    found: dict[PluginId, AdmittedPackage] = {}
    problems: list[str] = []
    pending: list[tuple[PluginId, Requirement]] = [
        (own_id, requirement) for requirement in package.manifest.requires
    ]
    while pending:
        requirer, requirement = pending.pop(0)
        if requirement.plugin_id == own_id:
            # A requirement cycle back to the plugin itself: ordering reports it.
            continue
        candidates = index.packages.get(requirement.plugin_id, ())
        if not candidates:
            problems.append(_not_found(requirer, requirement, index))
            continue
        if len(candidates) > 1:
            places = ", ".join(str(item.root) for item in candidates)
            problems.append(f"{requirement.plugin_id} is ambiguous under {index.root}: {places}")
            continue
        candidate = candidates[0]
        if not requirement.constraint.satisfied_by(candidate.manifest.version):
            problems.append(
                f"{requirer} requires {requirement.plugin_id} {requirement.constraint.text}: "
                f"{candidate.root} has version {candidate.manifest.version}"
            )
        if requirement.plugin_id not in found:
            found[requirement.plugin_id] = candidate
            pending.extend((requirement.plugin_id, item) for item in candidate.manifest.requires)
    return Resolution(packages=tuple(found.values()), problems=tuple(problems))
