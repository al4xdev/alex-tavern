from collections.abc import Callable
from typing import Protocol

from backend_logic.extensions.scope.operation import entered

from backend_logic.roles.character.act.contracts import ModelCall
from backend_logic.sessions.presentation.contracts import SuggestionsPayload
from backend_logic.sessions.suggest.actions.contracts import Input
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


class Suggest(Protocol):
    async def __call__(
        self,
        initial: Input,
        *,
        store: FileStore,
        locks: LockRegistry,
        call: ModelCall,
        new_operation_id: Callable[[], str],
    ) -> SuggestionsPayload: ...


def wrap(original_run: Suggest) -> Suggest:
    async def run(
        initial: Input,
        *,
        store: FileStore,
        locks: LockRegistry,
        call: ModelCall,
        new_operation_id: Callable[[], str],
    ) -> SuggestionsPayload:
        with entered("suggestions", session_id=initial.session_id, operation_id=None) as operation:

            def minted() -> str:
                # The retained presentation's id, minted under the lock before presenting.
                operation_id = new_operation_id()
                operation.bind_operation_id(operation_id)
                return operation_id

            return await original_run(
                initial, store=store, locks=locks, call=call, new_operation_id=minted
            )

    return run
