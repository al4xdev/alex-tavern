"""Activate an Experience: install what is missing, then replace the whole active set."""

from functools import cmp_to_key
from pathlib import Path
from typing import Self

from backend_logic.plugins.boot.pointers.contracts import ActivePointer
from backend_logic.plugins.boot.pointers.run import run as read_pointers
from backend_logic.plugins.catalog.contracts import Release
from backend_logic.plugins.catalog.plugins.run import run as read_releases
from backend_logic.plugins.environment.contracts import WheelInstaller
from backend_logic.plugins.experiences.contracts import (
    EXPERIENCES_DIRECTORY,
    ExperienceError,
    ExperiencePlugin,
)
from backend_logic.plugins.experiences.parse.run import run as parse_experience
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.plugins.store.activation.run import run as apply_change
from backend_logic.plugins.store.cached.run import run as cached
from backend_logic.plugins.store.contracts import Change, Installation, Installed, StoreError
from backend_logic.plugins.store.curated.contracts import Input as CuratedInput
from backend_logic.plugins.store.curated.run import run as install_curated
from backend_logic.plugins.store.selection import select
from backend_logic.storage.files import FileStore

from .container import Container
from .contracts import ExperienceActivation, Input


def _release_precedence(left: Release, right: Release) -> int:
    order = left.manifest.version.compare(right.manifest.version)
    return order or (left.sha256 > right.sha256) - (left.sha256 < right.sha256)


def _matches(release: Release, item: ExperiencePlugin) -> bool:
    return release.manifest.plugin_id == item.plugin_id and (
        item.version is None or str(release.manifest.version) == str(item.version)
    )


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def load(self, *, data_root: Path) -> Self:
        if self.container.input is None:
            raise RuntimeError("activation requires input")
        experience_id = self.container.input.experience_id
        try:
            document = FileStore(data_root).read_json(
                f"{EXPERIENCES_DIRECTORY}/{experience_id}.json"
            )
        except (OSError, ValueError) as error:
            raise ExperienceError(f"Cannot load Experience {experience_id}: {error}") from None
        self.container.experience = parse_experience(document)
        return self

    def read_catalog(self, *, catalog_root: Path) -> Self:
        self.container.releases = read_releases(catalog_root)
        return self

    def resolve_plugins(self, *, data_root: Path, catalog_root: Path) -> Self:
        """Each plugin resolves to the newest matching bundled release (installed if not yet
        cached), else to the newest matching cached installation. A null version therefore
        means the release this application ships, not an older upload."""
        experience = self.container.experience
        releases = self.container.releases
        if experience is None or releases is None:
            raise RuntimeError("resolution requires the Experience and the catalog")
        installed: list[Installed] = []
        targets: list[Installation] = []
        installations = list(cached(data_root))
        for item in experience.plugins:
            candidates = [release for release in releases if _matches(release, item)]
            try:
                if candidates:
                    release = max(candidates, key=cmp_to_key(_release_precedence))
                    exact = [
                        each
                        for each in installations
                        if each.manifest.plugin_id == item.plugin_id
                        and str(each.manifest.version) == str(release.manifest.version)
                        and each.sha256 == release.sha256
                    ]
                    if exact:
                        targets.append(exact[0])
                        continue
                    added = install_curated(
                        CuratedInput(item.plugin_id, release.manifest.version, release.sha256),
                        data_root=data_root,
                        catalog_root=catalog_root,
                    )
                    installed.append(added)
                    installations.append(added.installation)
                    targets.append(added.installation)
                else:
                    targets.append(
                        select(installations, item.plugin_id, version=item.version, sha256=None)
                    )
            except StoreError as error:
                raise ExperienceError(
                    f"Cannot install Experience dependency {item.plugin_id}: {error}"
                ) from None
        self.container.installed = tuple(installed)
        self.container.installations = tuple(installations)
        self.container.targets = tuple(targets)
        return self

    def plan_change(self, *, data_root: Path) -> Self:
        """Every other pointer goes (unreadable ones too); each plugin gets `order` = its
        index and its config is replaced by the Experience's."""
        experience = self.container.experience
        targets = self.container.targets
        installations = self.container.installations
        if experience is None or targets is None or installations is None:
            raise RuntimeError("planning requires the resolved plugins")
        pointers = tuple(
            ActivePointer(
                plugin_id=target.manifest.plugin_id,
                version=target.manifest.version,
                sha256=target.sha256,
                order=index,
            )
            for index, target in enumerate(targets)
        )
        desired = {item.plugin_id for item in experience.plugins}
        existing = read_pointers(data_root)
        others = [p.plugin_id for p in existing.pointers] + [i.plugin_id for i in existing.invalid]
        self.container.pointers = pointers
        self.container.change = Change(
            write=pointers,
            remove=tuple(sorted({plugin_id for plugin_id in others if plugin_id not in desired})),
            configs={item.plugin_id: item.config for item in experience.plugins},
            installations=installations,
        )
        return self

    def apply(self, *, data_root: Path, spaces: SpaceHost, environment: WheelInstaller) -> Self:
        change = self.container.change
        if change is None:
            raise RuntimeError("applying requires the planned change")
        self.container.applied = apply_change(
            change, data_root=data_root, spaces=spaces, environment=environment
        )
        return self

    def materialize(self) -> ExperienceActivation:
        c = self.container
        if c.experience is None or c.installed is None or c.applied is None:
            raise RuntimeError("Experience activation is incomplete")
        return ExperienceActivation(c.experience, c.installed, c.applied)
