"""Publish an extracted package into the immutable cache under its archive digest."""

import os
import shutil
from pathlib import Path
from typing import Self

from backend_logic.plugins.journal.sink import JournalSink
from backend_logic.plugins.package.admit.run import run as admit
from backend_logic.plugins.package.contracts import PackageError
from backend_logic.plugins.store.archive.contracts import Extracted
from backend_logic.plugins.store.contracts import (
    CACHE_DIRECTORY,
    Installation,
    Installed,
    StoreError,
)
from backend_logic.storage.files import FileStore

from .container import Container


def _fsync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Extracted) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> Extracted:
        if self.container.input is None:
            raise RuntimeError("installation requires an extracted package")
        return self.container.input

    def locate(self, *, data_root: Path) -> Self:
        extracted = self._input()
        manifest = extracted.package.manifest
        relative = f"{CACHE_DIRECTORY}/{manifest.plugin_id}/{manifest.version}/{extracted.sha256}"
        self.container.destination = FileStore(data_root).path(relative)
        return self

    def publish(self) -> Self:
        """Copy the admitted files into a staging sibling, fsync, then rename into place.

        An existing destination is the same archive (same digest), so it is kept as is:
        cached packages are immutable and reinstalling is idempotent. Only admitted files are
        copied, never links, caches or entries outside the package tree.
        """
        destination = self.container.destination
        if destination is None:
            raise RuntimeError("publishing requires the destination")
        if destination.is_dir():
            self.container.created = False
            return self
        package = self._input().package
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        staging = destination.with_name(f".{destination.name}.installing")
        if staging.exists():
            shutil.rmtree(staging)
        try:
            staging.mkdir(mode=0o700)
            for relative in package.tree.files:
                target = staging.joinpath(*relative.parts)
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                payload = (package.root / Path(*relative.parts)).read_bytes()
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "wb") as sink:
                    sink.write(payload)
                    sink.flush()
                    os.fsync(sink.fileno())
            os.replace(staging, destination)
            _fsync_directory(destination.parent)
        except OSError as error:
            shutil.rmtree(staging, ignore_errors=True)
            raise StoreError(f"Cannot cache plugin package: {error}") from None
        self.container.created = True
        return self

    def admit_destination(self) -> Self:
        """The installation is the cached copy, re-admitted where boot will read it."""
        destination = self.container.destination
        if destination is None or self.container.created is None:
            raise RuntimeError("admission requires the published destination")
        try:
            package = admit(destination)
        except PackageError as error:
            raise StoreError(f"Cached plugin package is invalid: {error}") from None
        self.container.installation = Installation(package, self._input().sha256)
        return self

    def journal(self, *, data_root: Path) -> Self:
        installation = self.container.installation
        if installation is None:
            raise RuntimeError("journaling requires the installation")
        JournalSink(data_root).event(
            installation.manifest.plugin_id,
            "installed",
            {"version": str(installation.manifest.version), "sha256": installation.sha256},
        )
        self.container.journaled = True
        return self

    def materialize(self) -> Installed:
        c = self.container
        if c.installation is None or c.created is None or not c.journaled:
            raise RuntimeError("installation is incomplete")
        return Installed(installation=c.installation, created=c.created)
