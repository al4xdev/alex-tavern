from collections.abc import Callable
from typing import Protocol

from backend_logic.extensions.scope.operation import entered

from backend_logic.roles.character.act.contracts import ModelCall
from backend_logic.sessions.compaction.contracts import Clock
from backend_logic.sessions.turn.execute.contracts import Input, TurnResult, TurnSinks
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


class Execute(Protocol):
    async def __call__(
        self,
        initial: Input,
        *,
        store: FileStore,
        locks: LockRegistry,
        call: ModelCall,
        clock: Clock,
        new_operation_id: Callable[[], str],
        sinks: TurnSinks | None = None,
    ) -> TurnResult: ...


def wrap(original_run: Execute) -> Execute:
    async def run(
        initial: Input,
        *,
        store: FileStore,
        locks: LockRegistry,
        call: ModelCall,
        clock: Clock,
        new_operation_id: Callable[[], str],
        sinks: TurnSinks | None = None,
    ) -> TurnResult:
        with entered("turn", session_id=initial.session_id, operation_id=None) as operation:

            def minted() -> str:
                # The retained turn presentation's id, minted after the commit: input and
                # beat wrappers of the turn see no operation id, its presentation does.
                operation_id = new_operation_id()
                operation.bind_operation_id(operation_id)
                return operation_id

            return await original_run(
                initial,
                store=store,
                locks=locks,
                call=call,
                clock=clock,
                new_operation_id=minted,
                sinks=sinks,
            )

    return run
