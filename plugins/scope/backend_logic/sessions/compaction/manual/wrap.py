from typing import Protocol

from backend_logic.extensions.scope.operation import entered

from backend_logic.roles.historian.summary.contracts import ModelCall
from backend_logic.sessions.compaction.complete.contracts import CompactLog
from backend_logic.sessions.compaction.contracts import Clock
from backend_logic.sessions.compaction.manual.contracts import Input, Output
from backend_logic.sessions.compaction.prepare.assemble.contracts import HistoryEncoder
from backend_logic.sessions.compaction.prepare.progress.contracts import Sink
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry


class Compact(Protocol):
    async def __call__(
        self,
        initial: Input,
        *,
        store: FileStore,
        locks: LockRegistry,
        call: ModelCall,
        log: CompactLog,
        encode: HistoryEncoder,
        clock: Clock,
        sink: Sink | None = None,
    ) -> Output: ...


def wrap(original_run: Compact) -> Compact:
    async def run(
        initial: Input,
        *,
        store: FileStore,
        locks: LockRegistry,
        call: ModelCall,
        log: CompactLog,
        encode: HistoryEncoder,
        clock: Clock,
        sink: Sink | None = None,
    ) -> Output:
        with entered("compaction", session_id=initial.session_id, operation_id=None):
            return await original_run(
                initial,
                store=store,
                locks=locks,
                call=call,
                log=log,
                encode=encode,
                clock=clock,
                sink=sink,
            )

    return run
