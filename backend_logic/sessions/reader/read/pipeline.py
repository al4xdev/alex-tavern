from collections.abc import Callable
from typing import Self

from backend_logic.presentation.contracts import OutputContext, OutputFilter
from backend_logic.storage.files import FileStore

from ...errors import SessionNotFoundError
from ...state.contracts import SessionId
from ...state.load import run as loading
from ..contracts import ReaderState
from ..present import run as presenting
from ..project import run as projecting
from ..project.contracts import Input as ProjectionInput
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: SessionId) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def load(self, *, store: FileStore) -> Self:
        if self.container.input is None:
            raise RuntimeError("Reader read requires session identity")
        self.container.state = loading.run(self.container.input, store=store).state
        if self.container.state is None:
            raise SessionNotFoundError(self.container.input)
        return self

    def project(self) -> Self:
        if self.container.state is None:
            raise RuntimeError("Reader projection requires loaded state")
        self.container.projected = projecting.run(
            ProjectionInput(
                self.container.state, self.container.state.control.controlled_character_id
            )
        )
        return self

    async def present(
        self, *, output_filter: OutputFilter, new_operation_id: Callable[[], str]
    ) -> Self:
        if self.container.state is None or self.container.projected is None:
            raise RuntimeError("Reader presentation requires loaded and projected state")
        self.container.output = await presenting.run(
            self.container.projected,
            output_filter=output_filter,
            context=OutputContext(
                self.container.state,
                max(1, self.container.state.history.current_turn_number),
                new_operation_id(),
            ),
        )
        return self

    def materialize(self) -> ReaderState:
        if self.container.output is None:
            raise RuntimeError("Reader read requires completed presentation")
        return self.container.output
