from collections.abc import Callable
from typing import Self

from backend_logic.sessions.turn.execute.contracts import TurnResult
from backend_logic.sessions.turn.present.output import run as presenting_turn
from backend_logic.storage.files import FileStore

from ..contracts import OpeningSuggestionsPayload, RetainablePayload, SuggestionsPayload
from ..retain import run as retaining
from ..retain.contracts import Input as RetainInput
from .container import Container, Stage
from .contracts import Input
from .opening_suggestions import run as presenting_openings
from .suggestions import run as presenting_suggestions


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    @property
    def operation_id(self) -> str:
        if self.container.operation_id is None:
            raise RuntimeError("Operation identity has not been assigned")
        return self.container.operation_id

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Presentation-output step requires stage {stage}")

    def assign_operation_id(self, *, new_operation_id: Callable[[], str]) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Presentation output requires input")
        self.container.operation_id = initial.operation_id or new_operation_id()
        self.container.stage = "identified"
        return self

    def retain(self, *, store: FileStore) -> Self:
        self._require("identified")
        initial, op_id = self.container.input, self.container.operation_id
        if initial is None or op_id is None:
            raise RuntimeError("Presentation retention requires an assigned operation id")
        retaining.run(
            RetainInput(
                initial.state.session_id,
                initial.operation,
                op_id,
                initial.state.revision,
                initial.state.control.controlled_character_id,
                initial.payload,
            ),
            store=store,
        )
        return self

    async def present(self) -> Self:
        """The per-operation presentation run; each payload kind has its own seam."""
        self._require("identified")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Presentation requires input")
        payload = initial.payload
        presented: RetainablePayload
        if isinstance(payload, TurnResult):
            presented = await presenting_turn.run(payload)
        elif isinstance(payload, SuggestionsPayload):
            presented = await presenting_suggestions.run(payload)
        elif isinstance(payload, OpeningSuggestionsPayload):
            presented = await presenting_openings.run(payload)
        self.container.output = presented
        self.container.stage = "presented"
        return self

    def materialize(self) -> RetainablePayload:
        self._require("presented")
        if self.container.output is None:
            raise RuntimeError("Presentation output has not completed")
        return self.container.output
