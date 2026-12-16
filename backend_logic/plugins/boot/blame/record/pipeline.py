from pathlib import Path
from typing import Self

from backend_logic.plugins.boot.blame.codec import decode, encode
from backend_logic.plugins.boot.blame.contracts import BLAME_PATH, BlameEntry, BlameRecord
from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import FileStore

from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        if not initial.blame.blamed:
            raise ValueError("a blame record needs at least one blamed plugin")
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> Input:
        if self.container.input is None:
            raise RuntimeError("recording blame requires input")
        return self.container.input

    def read_previous(self, *, data_root: Path) -> Self:
        try:
            self.container.previous = decode(FileStore(data_root).read_json(BLAME_PATH))
        except FileNotFoundError, ValueError:
            self.container.previous = None
        self.container.previous_read = True
        return self

    def merge(self) -> Self:
        """Earlier blame of the same fingerprint is kept; another fingerprint's is replaced."""
        initial = self._input()
        if not self.container.previous_read:
            raise RuntimeError("merging requires the previous record")
        previous = self.container.previous
        blamed: dict[PluginId, BlameEntry] = (
            dict(previous.blamed)
            if previous is not None and previous.fingerprint == initial.fingerprint
            else {}
        )
        failure = initial.blame
        for plugin_id in failure.blamed:
            blamed[plugin_id] = BlameEntry(
                failure.module, failure.error_type, failure.location, failure.message
            )
        self.container.record = BlameRecord(initial.fingerprint, blamed)
        return self

    def write(self, *, data_root: Path) -> Self:
        record = self.container.record
        if record is None:
            raise RuntimeError("writing requires a merged record")
        FileStore(data_root).write_json(BLAME_PATH, encode(record))
        self.container.written = True
        return self

    def materialize(self) -> BlameRecord:
        if self.container.record is None or not self.container.written:
            raise RuntimeError("blame recording is incomplete")
        return self.container.record
