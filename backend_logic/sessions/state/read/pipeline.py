from typing import Self

from backend_logic.storage.files import FileStore

from ..contracts import SessionId
from ..load import run as loading
from ..load.contracts import Output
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
            raise RuntimeError("Session read requires an identity")
        self.container.output = loading.run(self.container.input, store=store)
        return self

    def materialize(self) -> Output:
        if self.container.output is None:
            raise RuntimeError("Session read requires completed loading or absence")
        return self.container.output
