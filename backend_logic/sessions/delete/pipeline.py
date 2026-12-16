import shutil
from typing import Self

from backend_logic.storage.files import FileStore

from .container import Container, Stage
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Delete-session step requires stage {stage}")

    def remove(self, *, store: FileStore) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Delete session requires input")
        sid = initial.session_id
        if not sid.strip() or "/" in sid or "\\" in sid or sid in (".", ".."):
            raise ValueError("Session identity must be a confined single path component")
        directory = store.path(f"sessions/{sid}")
        if not directory.exists():
            self.container.deleted = False
        else:
            shutil.rmtree(directory)
            self.container.deleted = True
        self.container.stage = "removed"
        return self

    def materialize(self) -> bool:
        self._require("removed")
        if self.container.deleted is None:
            raise RuntimeError("Delete session has not completed")
        return self.container.deleted
