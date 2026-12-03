from collections.abc import Callable
from copy import deepcopy
from typing import Self

from backend_logic.conversation.contracts import BoundaryError
from backend_logic.presentation.contracts import OutputContext, OutputFilter, OutputTexts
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

    def project_and_select(self) -> Self:
        self._require("loaded")
        initial, state = self.container.input, self.container.state
        if initial is None or state is None:
            raise RuntimeError("Reader history selection requires loaded state")
        scope = scoping.run(ProjectionInput(state, state.control.controlled_character_id))
        rows = project_history.run(HistoryInput(state.history, scope))[-initial.limit :]
        self.container.rows = deepcopy(rows)
        self.container.selected = OutputTexts(
            "history",
            scope.viewer.routing_id,
            {f"{index}/content": row.content for index, row in enumerate(rows)},
        )
        self.container.stage = "selected"
        return self

    async def transform(
        self, *, output_filter: OutputFilter, new_operation_id: Callable[[], str]
    ) -> Self:
        self._require("selected")
        state, selected = self.container.state, self.container.selected
        if state is None or selected is None:
            raise RuntimeError("Reader history transformation requires selected texts")
        try:
            self.container.transformed = await output_filter.filter(
                deepcopy(selected),
                context=OutputContext(
                    state,
                    max(1, state.history.current_turn_number),
                    new_operation_id(),
                ),
            )
        except Exception as error:
            raise BoundaryError("output", "history", operation_id=None, committed=False) from error
        self.container.stage = "transformed"
        return self

    def render(self) -> Self:
        self._require("transformed")
        rows, selected, transformed = (
            self.container.rows,
            self.container.selected,
            self.container.transformed,
        )
        if rows is None or selected is None or transformed is None:
            raise RuntimeError("Reader history rendering requires transformation and baseline")
        try:
            selected.validate_transform(transformed)
            rendered = deepcopy(rows)
            for index, row in enumerate(rendered):
                row.content = transformed.texts[f"{index}/content"]
        except Exception as error:
            raise BoundaryError("output", "history", operation_id=None, committed=False) from error
        self.container.output = rendered
        self.container.stage = "rendered"
        return self

    def materialize(self) -> list[ReaderHistory]:
        self._require("rendered")
        if self.container.output is None:
            raise RuntimeError("Reader history has not completed rendering")
        return self.container.output
