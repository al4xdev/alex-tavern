from typing import Self

from backend_logic.conversation.contracts import BoundaryError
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

    async def present(self) -> Self:
        if self.container.projected is None:
            raise RuntimeError("Reader presentation requires projected state")
        try:
            self.container.output = await presenting.run(self.container.projected)
        except Exception as error:
            # Source state reads are not retained operations; cancellation is not Exception.
            raise BoundaryError("output", "state", operation_id=None, committed=False) from error
        return self

    def materialize(self) -> ReaderState:
        if self.container.output is None:
            raise RuntimeError("Reader read requires completed presentation")
        return self.container.output
