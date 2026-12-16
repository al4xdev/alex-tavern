from typing import Self

from backend_logic.storage.files import FileStore

from ...errors import SessionNotFoundError
from ...state.encode.run import run as encode_state
from ...state.load.run import run as load_state
from .container import Container
from .contracts import Input, Output


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def load(self, *, store: FileStore) -> Self:
        """Caller holds the session lock for this whole load."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Analysis state requires input")
        state = load_state(initial.session_id, store=store).state
        if state is None:
            raise SessionNotFoundError(initial.session_id)
        self.container.state = state
        return self

    def encode(self) -> Self:
        """Same canonical codec as persistence (source game_state_to_dict), no projection."""
        if self.container.state is None:
            raise RuntimeError("Analysis state encoding requires a loaded state")
        self.container.encoded = encode_state(self.container.state)
        return self

    def materialize(self) -> Output:
        if self.container.encoded is None:
            raise RuntimeError("Analysis state has not been encoded")
        return Output(self.container.encoded)
