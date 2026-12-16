from typing import Self

from backend_logic.storage.files import FileStore

from ..contracts import journal_path
from ..encode.contracts import Input as EncodeInput
from ..encode.run import run as encode_line
from ..write import append_line
from .container import Container
from .contracts import Input, Receipt


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        # Identity validation precedes encoding and any filesystem effect.
        pipe.container.relative = journal_path(initial.session_id)
        return pipe

    def encode(self, *, recorded_at: str) -> Self:
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Journal append requires input")
        self.container.line = encode_line(EncodeInput(initial.record, recorded_at))
        return self

    def append(self, *, store: FileStore) -> Self:
        """Caller holds journal_lock; see journal.write.append_line for the policy."""
        relative, line = self.container.relative, self.container.line
        if relative is None or line is None:
            raise RuntimeError("Journal append requires an encoded line")
        self.container.receipt = Receipt(append_line(store, relative, line))
        return self

    def materialize(self) -> Receipt:
        if self.container.receipt is None:
            raise RuntimeError("Journal append has not completed")
        return self.container.receipt
