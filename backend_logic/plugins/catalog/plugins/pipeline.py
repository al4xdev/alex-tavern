"""Every valid plugin source directory of the bundled catalog, packed and keyed."""

import os
from pathlib import Path
from typing import Self

from backend_logic.plugins.catalog.contracts import EXPERIENCES_SOURCE, Release
from backend_logic.plugins.package.admit.run import run as admit
from backend_logic.plugins.package.contracts import PackageError
from backend_logic.plugins.package.pack.run import run as pack

from .container import Container


def _name(entry: os.DirEntry[str]) -> str:
    return entry.name


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Path) -> Self:
        if not initial.is_absolute():
            raise ValueError("the catalog root must be absolute")
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def list_sources(self) -> Self:
        """Real subdirectories holding a plugin.json; hidden, private and Experience entries
        are not plugin sources. A missing catalog root is an empty catalog."""
        root = self.container.input
        if root is None:
            raise RuntimeError("listing requires the catalog root")
        try:
            with os.scandir(root) as iterator:
                entries = sorted(iterator, key=_name)
        except FileNotFoundError:
            entries = []
        sources: list[Path] = []
        for entry in entries:
            if entry.name.startswith((".", "_")) or entry.name == EXPERIENCES_SOURCE:
                continue
            if not entry.is_dir(follow_symlinks=False):
                continue
            if (root / entry.name / "plugin.json").is_file():
                sources.append(root / entry.name)
        self.container.sources = tuple(sources)
        return self

    def pack_sources(self) -> Self:
        """Invalid sources are left out: the catalog lists what can actually be installed.

        A second directory releasing an id and version already listed is left out too, so a
        release is identified by id and version as in the original hub.
        """
        sources = self.container.sources
        if sources is None:
            raise RuntimeError("packing requires the listed sources")
        releases: list[Release] = []
        seen: set[tuple[str, str]] = set()
        for source in sources:
            try:
                package = admit(source)
                packed = pack(package)
            except PackageError, OSError, ValueError:
                continue
            key = (str(package.manifest.plugin_id), str(package.manifest.version))
            if key in seen:
                continue
            seen.add(key)
            releases.append(Release(package.manifest, packed.sha256, source, source.name))
        self.container.releases = tuple(releases)
        return self

    def materialize(self) -> tuple[Release, ...]:
        if self.container.releases is None:
            raise RuntimeError("catalog reading is incomplete")
        return self.container.releases
