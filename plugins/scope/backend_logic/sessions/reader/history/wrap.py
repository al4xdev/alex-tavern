from typing import Protocol

from backend_logic.extensions.scope.operation import entered

from backend_logic.sessions.reader.contracts import ReaderHistory
from backend_logic.sessions.reader.history.contracts import Input
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


class History(Protocol):
    async def __call__(
        self, initial: Input, *, store: FileStore, locks: LockRegistry
    ) -> list[ReaderHistory]: ...


def wrap(original_run: History) -> History:
    async def run(initial: Input, *, store: FileStore, locks: LockRegistry) -> list[ReaderHistory]:
        with entered("history", session_id=initial.session_id, operation_id=None):
            return await original_run(initial, store=store, locks=locks)

    return run
