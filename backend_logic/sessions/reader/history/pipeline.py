from copy import deepcopy
from typing import Self

from backend_logic.conversation.contracts import BoundaryError
from backend_logic.storage.files import FileStore

from ...errors import SessionNotFoundError
from ...state.load import run as loading
from ..contracts import ReaderHistory
from ..project.contracts import Input as ProjectionInput
from ..project.history import run as project_history
from ..project.history.contracts import Input as HistoryInput
from ..project.scope import run as scoping
from .container import Container, Stage
from .contracts import Input
from .present import run as presenting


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
            raise RuntimeError(f"Reader-history step requires stage {stage}")

    def load(self, *, store: FileStore) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Reader history requires input")
        if initial.limit < 0:
            raise ValueError("History limit must be nonnegative")
        state = loading.run(initial.session_id, store=store).state
        if state is None:
            raise SessionNotFoundError(initial.session_id)
        self.container.state = state
        self.container.stage = "loaded"
        return self

    def project(self) -> Self:
        self._require("loaded")
        initial, state = self.container.input, self.container.state
        if initial is None or state is None:
            raise RuntimeError("Reader history projection requires loaded state")
        scope = scoping.run(ProjectionInput(state, state.control.controlled_character_id))
        rows = project_history.run(HistoryInput(state.history, scope))[-initial.limit :]
        self.container.rows = deepcopy(rows)
        self.container.stage = "projected"
        return self

    async def present(self) -> Self:
        self._require("projected")
        rows = self.container.rows
        if rows is None:
            raise RuntimeError("Reader history presentation requires projected rows")
        try:
            self.container.output = await presenting.run(rows)
        except Exception as error:
            # Source history reads are not retained operations; cancellation is not Exception.
            raise BoundaryError("output", "history", operation_id=None, committed=False) from error
        self.container.stage = "presented"
        return self

    def materialize(self) -> list[ReaderHistory]:
        self._require("presented")
        if self.container.output is None:
            raise RuntimeError("Reader history has not completed presentation")
        return self.container.output
