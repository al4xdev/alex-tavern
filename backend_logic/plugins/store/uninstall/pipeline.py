"""Remove one cached package that is neither active nor loaded."""

import os
import shutil
from pathlib import Path
from typing import Self

from backend_logic.plugins.boot.pointers.run import run as read_pointers
from backend_logic.plugins.journal.sink import JournalSink
from backend_logic.plugins.package.admit.run import run as admit
from backend_logic.plugins.package.contracts import PackageError
from backend_logic.plugins.store.contracts import CACHE_DIRECTORY, InstallationKey, StoreError
from backend_logic.storage.files import FileStore

from .container import Container
from .contracts import Input, Uninstalled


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
            raise RuntimeError("uninstalling requires input")
        return self.container.input

    def _label(self) -> str:
        wanted = self._input()
        return f"{wanted.plugin_id}@{wanted.version}#{wanted.sha256}"

    def locate(self, *, data_root: Path) -> Self:
        wanted = self._input()
        destination = FileStore(data_root).path(
            f"{CACHE_DIRECTORY}/{wanted.plugin_id}/{wanted.version}/{wanted.sha256}"
        )
        if destination.is_symlink() or not destination.is_dir():
            raise StoreError(f"Installed package not found: {self._label()}")
        self.container.destination = destination
        return self

    def check_package(self) -> Self:
        destination = self.container.destination
        if destination is None:
            raise RuntimeError("checking requires the located package")
        wanted = self._input()
        try:
            manifest = admit(destination).manifest
        except PackageError as error:
            raise StoreError(f"Installed package is invalid: {error}") from None
        if manifest.plugin_id != wanted.plugin_id or str(manifest.version) != str(wanted.version):
            raise StoreError("Installed package selection does not match its manifest")
        self.container.checked = True
        return self

    def refuse_in_use(self, *, data_root: Path) -> Self:
        """The active installation is never removed (deactivate it first), nor one the
        running process loaded at boot: its modules and frontend assets are still served
        from the cached directory until the next restart."""
        if not self.container.checked:
            raise RuntimeError("refusal checks follow the package check")
        wanted = self._input()
        for pointer in read_pointers(data_root).pointers:
            if (
                pointer.plugin_id == wanted.plugin_id
                and str(pointer.version) == str(wanted.version)
                and pointer.sha256 == wanted.sha256
            ):
                raise StoreError(f"{self._label()} is active; deactivate it before removing it")
        if InstallationKey(wanted.plugin_id, wanted.version, wanted.sha256) in wanted.in_use:
            raise StoreError(
                f"{self._label()} is loaded by the running application; restart before removing it"
            )
        return self

    def remove(self) -> Self:
        """Rename out of the cache first so a partial removal is never listed as installed;
        then drop the version and id directories if they became empty."""
        destination = self.container.destination
        if destination is None:
            raise RuntimeError("removal requires the located package")
        retired = destination.with_name(f".{destination.name}.removing")
        if retired.exists():
            shutil.rmtree(retired)
        os.replace(destination, retired)
        shutil.rmtree(retired)
        for parent in (destination.parent, destination.parent.parent):
            try:
                parent.rmdir()
            except OSError:
                break
        self.container.removed = True
        return self

    def journal(self, *, data_root: Path) -> Self:
        if not self.container.removed:
            raise RuntimeError("journaling follows the removal")
        wanted = self._input()
        JournalSink(data_root).event(
            wanted.plugin_id,
            "uninstalled",
            {"version": str(wanted.version), "sha256": wanted.sha256, "deactivated": False},
        )
        self.container.journaled = True
        return self

    def materialize(self) -> Uninstalled:
        if not self.container.journaled:
            raise RuntimeError("uninstalling is incomplete")
        wanted = self._input()
        return Uninstalled(wanted.plugin_id, wanted.version, wanted.sha256)
