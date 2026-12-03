from typing import Self

from backend_logic.llm.evidence.journal.contracts import Page
from backend_logic.llm.evidence.journal.read.page.contracts import Input as PageInput
from backend_logic.llm.evidence.journal.read.page.run import run as read_page
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ...errors import SessionNotFoundError
from ...state.load.run import run as load_state
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        # Fail before waiting for the session lock; the reader re-checks its own contract.
        if (
            isinstance(initial.offset, bool)
            or isinstance(initial.limit, bool)
            or initial.offset < 0
            or not 1 <= initial.limit <= 1000
        ):
            raise ValueError("Debug pagination requires offset >= 0 and limit in 1..1000")
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def require_session(self, *, store: FileStore) -> Self:
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Analysis debug requires input")
        if load_state(initial.session_id, store=store).state is None:
            raise SessionNotFoundError(initial.session_id)
        self.container.exists = True
        return self

    async def read(self, *, store: FileStore, locks: LockRegistry) -> Self:
        initial = self.container.input
        if initial is None or self.container.exists is not True:
            raise RuntimeError("Analysis debug reading requires an existing session")
        self.container.page = await read_page(
            PageInput(initial.session_id, initial.offset, initial.limit),
            store=store,
            locks=locks,
        )
        return self

    def materialize(self) -> Page:
        if self.container.page is None:
            raise RuntimeError("Analysis debug page has not been read")
        return self.container.page
