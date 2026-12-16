from typing import Protocol

from backend_logic.extensions.scope.operation import entered

from backend_logic.sessions.undo.contracts import Input, Output, UndoLog
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


class Undo(Protocol):
    async def __call__(
        self, initial: Input, *, store: FileStore, locks: LockRegistry, log: UndoLog
    ) -> Output: ...


def wrap(original_run: Undo) -> Undo:
    async def run(initial: Input, *, store: FileStore, locks: LockRegistry, log: UndoLog) -> Output:
        with entered("undo", session_id=initial.session_id, operation_id=None):
            return await original_run(initial, store=store, locks=locks, log=log)

    return run
