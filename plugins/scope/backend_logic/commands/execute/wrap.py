from collections.abc import Callable
from typing import Protocol

from backend_logic.extensions.scope.operation import entered

from backend_logic.commands.execute.contracts import CommandLog, Executed, Input
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


class Execute(Protocol):
    async def __call__(
        self,
        initial: Input,
        *,
        store: FileStore,
        locks: LockRegistry,
        new_operation_id: Callable[[], str],
        log: CommandLog,
    ) -> Executed: ...


def wrap(original_run: Execute) -> Execute:
    async def run(
        initial: Input,
        *,
        store: FileStore,
        locks: LockRegistry,
        new_operation_id: Callable[[], str],
        log: CommandLog,
    ) -> Executed:
        with entered("command", session_id=initial.session_id, operation_id=None) as operation:

            def minted() -> str:
                # The command's operation id, minted under the lock before the handler runs.
                operation_id = new_operation_id()
                operation.bind_operation_id(operation_id)
                return operation_id

            return await original_run(
                initial, store=store, locks=locks, new_operation_id=minted, log=log
            )

    return run
