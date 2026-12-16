"""Plugin store records (plugins2.md section 6).

Layout under the data root, as in the original: immutable extracted packages at
`plugins/cached/<id>/<version>/<sha256>/` keyed by the SHA-256 of the archive bytes, one
activation pointer per active plugin at `plugins/started/<id>.json`
(`backend_logic.plugins.boot.pointers`), per-plugin config through the plugin spaces and the
environment at `plugins/environment/`. Every mutation is journaled; nothing is hot-loaded:
activation changes take effect at the next boot.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from backend_logic.plugins.boot.pointers.contracts import ActivePointer
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.environment.contracts import EnvironmentReport
from backend_logic.plugins.package.contracts import (
    AdmittedPackage,
    Permission,
    PluginManifest,
    Requirement,
    Sha256Digest,
)
from backend_logic.plugins.package.version import SemVer, VersionConstraint
from backend_logic.storage.files import JsonValue

CACHE_DIRECTORY = "plugins/cached"


class StoreError(ValueError):
    """The lifecycle request cannot be honored; the message is for people (HTTP 422)."""


@dataclass(frozen=True)
class Installation:
    """An admitted package in the cache; `package.root` is its cached directory."""

    package: AdmittedPackage
    sha256: Sha256Digest

    @property
    def manifest(self) -> PluginManifest:
        return self.package.manifest

    def points_to(self, pointer: ActivePointer) -> bool:
        return (
            self.manifest.plugin_id == pointer.plugin_id
            and str(self.manifest.version) == str(pointer.version)
            and self.sha256 == pointer.sha256
        )


@dataclass(frozen=True)
class Installed:
    """`created` is False when the same archive was already cached (installs are idempotent)."""

    installation: Installation
    created: bool


@dataclass(frozen=True)
class InstallationKey:
    """Identity of one cached package, e.g. one loaded by the running process."""

    plugin_id: PluginId
    version: SemVer
    sha256: Sha256Digest


@dataclass(frozen=True)
class Change:
    """An activation change: pointers to write and pointer files to remove, applied together.

    `installations` are the cached packages the resulting set may point to (their python
    requirements make the environment). `configs` replace whole plugin configs (Experience
    activation). Ids in `write` and `remove` are disjoint.
    """

    write: tuple[ActivePointer, ...]
    remove: tuple[PluginId, ...]
    configs: Mapping[PluginId, Mapping[str, JsonValue]]
    installations: tuple[Installation, ...]


@dataclass(frozen=True)
class Applied:
    """`previous`/`current` are the valid active sets before and after; `removed` lists only
    pointer files that existed; `environment` was built for `current`."""

    previous: tuple[ActivePointer, ...]
    current: tuple[ActivePointer, ...]
    written: tuple[ActivePointer, ...]
    removed: tuple[PluginId, ...]
    environment: EnvironmentReport


type InventoryState = Literal[
    "not_installed",
    "update_available",
    "catalog_older",
    "release_conflict",
    "candidate_available",
    "current",
]


@dataclass(frozen=True)
class RequirementChange:
    plugin_id: PluginId
    before: VersionConstraint
    after: VersionConstraint


@dataclass(frozen=True)
class ManifestDiff:
    """What an update changes for review: permissions, requirements, code and wheels."""

    permissions_added: tuple[Permission, ...]
    permissions_removed: tuple[Permission, ...]
    requires_added: tuple[Requirement, ...]
    requires_removed: tuple[Requirement, ...]
    requires_changed: tuple[RequirementChange, ...]
    before: PluginManifest
    after: PluginManifest


@dataclass(frozen=True)
class CuratedCandidate:
    """The newest catalog release of a plugin; `diff` is against the active (else newest)
    cached installation, None when nothing is installed."""

    manifest: PluginManifest
    sha256: Sha256Digest
    cached: bool
    diff: ManifestDiff | None


@dataclass(frozen=True)
class InventoryEntry:
    """One logical plugin: its cached installations (newest first) and catalog candidate."""

    plugin_id: PluginId
    name: str
    state: InventoryState
    active: Installation | None
    cached: tuple[Installation, ...]
    curated: CuratedCandidate | None
