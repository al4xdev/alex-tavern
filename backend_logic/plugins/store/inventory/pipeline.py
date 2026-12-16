"""Group installations and catalog releases by plugin id (original `plugin_inventory`)."""

from functools import cmp_to_key
from typing import Self

from backend_logic.plugins.catalog.contracts import Release
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.package.contracts import PluginManifest
from backend_logic.plugins.store.contracts import (
    CuratedCandidate,
    Installation,
    InventoryEntry,
    InventoryState,
    ManifestDiff,
    RequirementChange,
)
from backend_logic.plugins.store.selection import newest_first

from .container import Container
from .contracts import Input


def _release_precedence(left: Release, right: Release) -> int:
    order = left.manifest.version.compare(right.manifest.version)
    return order or (left.sha256 > right.sha256) - (left.sha256 < right.sha256)


def _diff(current: PluginManifest, candidate: PluginManifest) -> ManifestDiff:
    before = {item.plugin_id: item for item in current.requires}
    after = {item.plugin_id: item for item in candidate.requires}
    return ManifestDiff(
        permissions_added=tuple(sorted(set(candidate.permissions) - set(current.permissions))),
        permissions_removed=tuple(sorted(set(current.permissions) - set(candidate.permissions))),
        requires_added=tuple(after[key] for key in sorted(after.keys() - before.keys())),
        requires_removed=tuple(before[key] for key in sorted(before.keys() - after.keys())),
        requires_changed=tuple(
            RequirementChange(key, before[key].constraint, after[key].constraint)
            for key in sorted(before.keys() & after.keys())
            if before[key].constraint.text != after[key].constraint.text
        ),
        before=current,
        after=candidate,
    )


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> Input:
        if self.container.input is None:
            raise RuntimeError("the inventory requires input")
        return self.container.input

    def group(self) -> Self:
        cached: dict[PluginId, list[Installation]] = {}
        for installation in self._input().installations:
            cached.setdefault(installation.manifest.plugin_id, []).append(installation)
        releases: dict[PluginId, list[Release]] = {}
        for release in self._input().releases:
            releases.setdefault(release.manifest.plugin_id, []).append(release)
        self.container.cached = cached
        self.container.releases = releases
        return self

    def classify(self) -> Self:
        """The original state rules, compared by SemVer precedence against the active (else
        newest cached) installation; `release_conflict` is one version with two digests."""
        cached = self.container.cached
        releases = self.container.releases
        if cached is None or releases is None:
            raise RuntimeError("classification requires grouped installations and releases")
        pointers = self._input().pointers
        entries: list[InventoryEntry] = []
        for plugin_id in sorted(cached.keys() | releases.keys()):
            installations = tuple(newest_first(cached.get(plugin_id, [])))
            active = next(
                (item for item in installations if any(item.points_to(p) for p in pointers)),
                None,
            )
            reference = active if active is not None else next(iter(installations), None)
            candidates = releases.get(plugin_id, [])
            candidate = max(candidates, key=cmp_to_key(_release_precedence), default=None)
            state: InventoryState = "not_installed"
            curated: CuratedCandidate | None = None
            if candidate is not None:
                exact_cached = any(
                    str(item.manifest.version) == str(candidate.manifest.version)
                    and item.sha256 == candidate.sha256
                    for item in installations
                )
                if reference is not None:
                    relation = candidate.manifest.version.compare(reference.manifest.version)
                    if relation == 0 and candidate.sha256 != reference.sha256:
                        state = "release_conflict"
                    elif relation > 0:
                        state = "update_available"
                    elif relation < 0:
                        state = "catalog_older"
                    elif active is not None and exact_cached and active.sha256 == candidate.sha256:
                        state = "current"
                    else:
                        state = "candidate_available"
                curated = CuratedCandidate(
                    manifest=candidate.manifest,
                    sha256=candidate.sha256,
                    cached=exact_cached,
                    diff=(
                        None if reference is None else _diff(reference.manifest, candidate.manifest)
                    ),
                )
            elif reference is not None:
                state = "current"
            identity = reference.manifest if reference is not None else None
            if identity is None and candidate is not None:
                identity = candidate.manifest
            if identity is None:
                continue
            entries.append(
                InventoryEntry(
                    plugin_id=plugin_id,
                    name=identity.name,
                    state=state,
                    active=active,
                    cached=installations,
                    curated=curated,
                )
            )
        self.container.entries = tuple(entries)
        return self

    def materialize(self) -> tuple[InventoryEntry, ...]:
        if self.container.entries is None:
            raise RuntimeError("the inventory is incomplete")
        return self.container.entries
