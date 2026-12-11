"""Install a release of the bundled catalog through the same path as an uploaded ZIP."""

import tempfile
from functools import cmp_to_key
from pathlib import Path
from typing import Self

from backend_logic.plugins.catalog.contracts import Release
from backend_logic.plugins.catalog.plugins.run import run as read_releases
from backend_logic.plugins.package.admit.run import run as admit
from backend_logic.plugins.package.contracts import PackageError
from backend_logic.plugins.package.pack.run import run as pack
from backend_logic.plugins.store.contracts import Installed, StoreError
from backend_logic.plugins.store.install.run import run as install

from .container import Container
from .contracts import Input


def _precedence(left: Release, right: Release) -> int:
    order = left.manifest.version.compare(right.manifest.version)
    return order or (left.sha256 > right.sha256) - (left.sha256 < right.sha256)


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
            raise RuntimeError("curated installation requires input")
        return self.container.input

    def read_catalog(self, *, catalog_root: Path) -> Self:
        self.container.releases = read_releases(catalog_root)
        return self

    def select_release(self) -> Self:
        releases = self.container.releases
        if releases is None:
            raise RuntimeError("selection requires the catalog")
        wanted = self._input()
        matches = [
            release
            for release in releases
            if release.manifest.plugin_id == wanted.plugin_id
            and (wanted.version is None or str(release.manifest.version) == str(wanted.version))
            and (wanted.sha256 is None or release.sha256 == wanted.sha256)
        ]
        if not matches:
            raise StoreError(f"Plugin {wanted.plugin_id} is not in the bundled catalog")
        self.container.release = max(matches, key=cmp_to_key(_precedence))
        return self

    def pack_release(self) -> Self:
        """Pack the source again and verify the digest the catalog listed for it."""
        release = self.container.release
        if release is None:
            raise RuntimeError("packing requires the selected release")
        try:
            packed = pack(admit(release.source))
        except (PackageError, OSError) as error:
            raise StoreError(f"Curated release {release.artifact} is invalid: {error}") from None
        if packed.sha256 != release.sha256:
            raise StoreError(
                f"Curated release digest mismatch: expected {release.sha256}, "
                f"packed {packed.sha256}"
            )
        self.container.archive = packed.archive
        return self

    def install(self, *, data_root: Path) -> Self:
        release = self.container.release
        archive = self.container.archive
        if release is None or archive is None:
            raise RuntimeError("installation requires the packed release")
        with tempfile.TemporaryDirectory(prefix="alex-tavern-curated-") as scratch:
            path = Path(scratch) / f"{release.manifest.plugin_id}.zip"
            path.write_bytes(archive)
            installed = install(path, data_root=data_root)
        manifest = installed.installation.manifest
        if (
            installed.installation.sha256 != release.sha256
            or manifest.plugin_id != release.manifest.plugin_id
            or str(manifest.version) != str(release.manifest.version)
        ):
            raise StoreError("Curated artifact does not match its catalog release")
        self.container.installed = installed
        return self

    def materialize(self) -> Installed:
        if self.container.installed is None:
            raise RuntimeError("curated installation is incomplete")
        return self.container.installed
