"""Every valid package in `plugins/cached/<id>/<version>/<sha256>/`."""

import os
import re
from pathlib import Path
from typing import Self

from backend_logic.plugins.contracts import parse_plugin_id
from backend_logic.plugins.package.admit.run import run as admit
from backend_logic.plugins.package.contracts import PackageError, Sha256Digest
from backend_logic.plugins.package.version import SemVer, VersionError
from backend_logic.plugins.store.contracts import CACHE_DIRECTORY, Installation
from backend_logic.plugins.store.selection import newest_first
from backend_logic.storage.files import FileStore

from .container import Container

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _directories(path: Path) -> list[str]:
    """Real subdirectory names; staging (`.<sha>.installing`) and hidden entries excluded."""
    try:
        with os.scandir(path) as iterator:
            return sorted(
                entry.name
                for entry in iterator
                if not entry.name.startswith(".") and entry.is_dir(follow_symlinks=False)
            )
    except FileNotFoundError:
        return []


def _plugin_id(installation: Installation) -> str:
    return installation.manifest.plugin_id


def _canonical_version(text: str) -> bool:
    try:
        return str(SemVer.parse(text)) == text
    except VersionError:
        return False


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Path) -> Self:
        if not initial.is_absolute():
            raise ValueError("the data root must be absolute")
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def list_directories(self) -> Self:
        """Only names an install could have written: a plugin id, a canonical version and a
        digest. Anything else in the cache is not an installation."""
        if self.container.input is None:
            raise RuntimeError("listing requires the data root")
        cache = FileStore(self.container.input).path(CACHE_DIRECTORY)
        found: list[Path] = []
        for plugin_name in _directories(cache):
            if parse_plugin_id(plugin_name) is None:
                continue
            for version_name in _directories(cache / plugin_name):
                if not _canonical_version(version_name):
                    continue
                for digest_name in _directories(cache / plugin_name / version_name):
                    if _SHA256.fullmatch(digest_name):
                        found.append(cache / plugin_name / version_name / digest_name)
        self.container.directories = tuple(found)
        return self

    def admit_packages(self) -> Self:
        """A package that no longer admits or names another id/version is left out."""
        directories = self.container.directories
        if directories is None:
            raise RuntimeError("admission requires the listed directories")
        installations: list[Installation] = []
        for directory in directories:
            try:
                package = admit(directory)
            except PackageError, OSError, ValueError:
                continue
            manifest = package.manifest
            if (
                manifest.plugin_id != directory.parent.parent.name
                or str(manifest.version) != directory.parent.name
            ):
                continue
            installations.append(Installation(package, Sha256Digest(directory.name)))
        self.container.installations = tuple(installations)
        return self

    def materialize(self) -> tuple[Installation, ...]:
        if self.container.installations is None:
            raise RuntimeError("cache listing is incomplete")
        # Grouped by id (a stable sort), newest first within each id.
        return tuple(sorted(newest_first(self.container.installations), key=_plugin_id))
