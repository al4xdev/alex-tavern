from typing import Protocol

from backend_logic.extensions.scope.operation import entered

from backend_logic.sessions.compaction.restore.contracts import Input, Output, RestoreLog
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


class Restore(Protocol):
    async def __call__(
        self, initial: Input, *, store: FileStore, locks: LockRegistry, log: RestoreLog
    ) -> Output: ...


def wrap(original_run: Restore) -> Restore:
    async def run(
        initial: Input, *, store: FileStore, locks: LockRegistry, log: RestoreLog
    ) -> Output:
        with entered("restore", session_id=initial.session_id, operation_id=None):
            return await original_run(initial, store=store, locks=locks, log=log)

    return run
