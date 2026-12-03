from typing import Self

from backend_logic.llm.evidence.journal.read.tail.contracts import Input as TailInput
from backend_logic.llm.evidence.journal.read.tail.run import run as read_tail
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ...errors import SessionNotFoundError
from ...state.load.run import run as load_state
from .container import Container
from .contracts import Input, Output


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        # Fail before waiting for the session lock; the reader re-checks its own contract.
        if isinstance(initial.limit, bool) or not 1 <= initial.limit <= 1000:
            raise ValueError("Debug log limit must be in 1..1000")
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def require_session(self, *, store: FileStore) -> Self:
        """Caller holds the session lock. Incompatible/corrupt state errors propagate."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Debug log requires input")
        if load_state(initial.session_id, store=store).state is None:
            raise SessionNotFoundError(initial.session_id)
        self.container.exists = True
        return self

    async def read(self, *, store: FileStore, locks: LockRegistry) -> Self:
        initial = self.container.input
        if initial is None or self.container.exists is not True:
            raise RuntimeError("Debug log reading requires an existing session")
        self.container.entries = await read_tail(
            TailInput(initial.session_id, initial.limit), store=store, locks=locks
        )
        return self

    def materialize(self) -> Output:
        if self.container.entries is None:
            raise RuntimeError("Debug log has not been read")
        return Output(self.container.entries)
