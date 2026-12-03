from typing import Self

from backend_logic.storage.files import FileStore

from ..history import InputRecord
from ..load import run as loading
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
            raise RuntimeError(f"History-read step requires stage {stage}")

    def read_slice(self, *, store: FileStore) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("History read requires input")
        if initial.limit < 0:
            raise ValueError("History limit must be nonnegative")
        state = loading.run(initial.session_id, store=store).state
        self.container.output = (
            [] if state is None else list(state.history.inputs[-initial.limit :])
        )
        self.container.stage = "sliced"
        return self

    def materialize(self) -> list[InputRecord]:
        self._require("sliced")
        if self.container.output is None:
            raise RuntimeError("History read has not completed")
        return self.container.output
