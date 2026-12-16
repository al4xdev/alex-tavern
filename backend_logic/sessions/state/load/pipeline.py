from typing import Self

from backend_logic.storage.files import FileStore

from ..contracts import SessionId
from ..decode import run as decoding
from ..decode.contracts import Input as DecodeInput
from .container import Container
from .contracts import DocumentRead, Output


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: SessionId) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def read_document(self, *, store: FileStore) -> Self:
        """Caller holds the session lock; no reacquisition, mkdir, repair or write."""
        if self.container.input is None:
            raise RuntimeError("Session read requires an identity")
        try:
            value = store.read_json(f"sessions/{self.container.input}/state.json")
        except FileNotFoundError:
            value = None
        self.container.document = DocumentRead(value)
        return self

    def decode(self) -> Self:
        if self.container.input is None or self.container.document is None:
            raise RuntimeError("Session decode requires completed document read")
        document = self.container.document.value
        self.container.output = Output(
            None if document is None else decoding.run(DecodeInput(document, self.container.input))
        )
        return self

    def materialize(self) -> Output:
        if self.container.output is None:
            raise RuntimeError("Session read requires completed decoding or absence")
        return self.container.output
