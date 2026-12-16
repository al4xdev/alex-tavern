from typing import Protocol

from backend_logic.extensions.scope.operation import entered

from backend_logic.sessions.reader.contracts import ReaderState
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


class Read(Protocol):
    async def __call__(
        self, initial: SessionId, *, store: FileStore, locks: LockRegistry
    ) -> ReaderState: ...


def wrap(original_run: Read) -> Read:
    async def run(initial: SessionId, *, store: FileStore, locks: LockRegistry) -> ReaderState:
        with entered("state", session_id=initial, operation_id=None):
            return await original_run(initial, store=store, locks=locks)

    return run
