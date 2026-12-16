"""Build the plugin environment beside the published one and swap it in."""

import hashlib
import os
import shutil
import tempfile
from pathlib import Path
from typing import Self

from backend_logic.plugins.environment.contracts import (
    ENVIRONMENT_DIRECTORY,
    EnvironmentReport,
    Input,
    WheelInstaller,
)
from backend_logic.storage.files import FileStore

from .container import Container

_FINGERPRINT = "fingerprint"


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
            raise RuntimeError("the environment rebuild requires input")
        return self.container.input

    def fingerprint(self) -> Self:
        """Order-independent, as in the original: the same set in another order is current."""
        text = "\n".join(sorted(self._input().requirements))
        self.container.fingerprint = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return self

    def read_current(self, *, data_root: Path) -> Self:
        fingerprint = self.container.fingerprint
        if fingerprint is None:
            raise RuntimeError("comparison requires the fingerprint")
        try:
            published = FileStore(data_root).read_bytes(f"{ENVIRONMENT_DIRECTORY}/{_FINGERPRINT}")
        except FileNotFoundError:
            self.container.current = False
            return self
        self.container.current = published.decode("utf-8", errors="replace") == fingerprint
        return self

    def is_current(self) -> bool:
        if self.container.current is None:
            raise RuntimeError("the published environment has not been read")
        return self.container.current

    def build(self, *, data_root: Path, installer: WheelInstaller) -> Self:
        """Install into a fresh sibling of the published directory, then record the fingerprint.

        The staging directory lives in `plugins/` so the swap is a same-filesystem rename. A
        failed install removes it and leaves the published environment untouched.
        """
        fingerprint = self.container.fingerprint
        if fingerprint is None or self.container.current is not False:
            raise RuntimeError("building requires a stale environment")
        plugins = FileStore(data_root).path("plugins")
        plugins.mkdir(mode=0o700, exist_ok=True)
        staged = Path(tempfile.mkdtemp(prefix=".environment-", dir=plugins))
        try:
            requirements = self._input().requirements
            if requirements:
                installer.install(requirements, staged)
            (staged / _FINGERPRINT).write_text(fingerprint, encoding="utf-8")
        except BaseException:
            shutil.rmtree(staged, ignore_errors=True)
            raise
        self.container.staged = staged
        return self

    def publish(self, *, data_root: Path) -> Self:
        """Swap the staged directory in; the previous one is removed only after the swap."""
        staged = self.container.staged
        if staged is None:
            raise RuntimeError("publishing requires a built environment")
        target = FileStore(data_root).path(ENVIRONMENT_DIRECTORY)
        retired = target.with_name(f".{target.name}.old")
        try:
            if retired.exists():
                shutil.rmtree(retired)
            if target.exists():
                os.replace(target, retired)
            os.replace(staged, target)
        except BaseException:
            if not target.exists() and retired.exists():
                os.replace(retired, target)
            shutil.rmtree(staged, ignore_errors=True)
            raise
        shutil.rmtree(retired, ignore_errors=True)
        self.container.published = True
        return self

    def materialize(self) -> EnvironmentReport:
        fingerprint = self.container.fingerprint
        current = self.container.current
        if fingerprint is None or current is None or (not current and not self.container.published):
            raise RuntimeError("the environment rebuild is incomplete")
        return EnvironmentReport(
            changed=not current,
            fingerprint=fingerprint,
            requirements=self._input().requirements,
        )
