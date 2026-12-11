from collections.abc import Callable
from typing import Protocol

from backend_logic.extensions.scope.operation import entered

from backend_logic.sessions.presentation.contracts import RetainablePayload
from backend_logic.sessions.presentation.retry.contracts import Input
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


class Retry(Protocol):
    async def __call__(
        self,
        initial: Input,
        *,
        store: FileStore,
        locks: LockRegistry,
        new_operation_id: Callable[[], str],
    ) -> RetainablePayload: ...


def wrap(original_run: Retry) -> Retry:
    async def run(
        initial: Input,
        *,
        store: FileStore,
        locks: LockRegistry,
        new_operation_id: Callable[[], str],
    ) -> RetainablePayload:
        # A retry re-presents the retained operation under its own id.
        with entered(
            "presentation-retry",
            session_id=initial.session_id,
            operation_id=initial.operation_id or None,
        ) as operation:

            def minted() -> str:
                operation_id = new_operation_id()
                operation.bind_operation_id(operation_id)
                return operation_id

            return await original_run(initial, store=store, locks=locks, new_operation_id=minted)

    return run
