from backend_logic.roles.historian.summary.contracts import ModelCall
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..complete.contracts import CompactLog
from ..contracts import Clock
from ..prepare.assemble.contracts import HistoryEncoder
from ..prepare.progress.contracts import Sink
from .contracts import Input, Output
from .pipeline import Pipe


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
    """Source `Runner.compact_session` (runner.py 3332-3346) and its publication 3540-3629.

    Everything, including the `completed` event, runs under the session lock, as in the
    Source. A skip returns the Report without touching storage.
    """
    async with locks.session(initial.session_id):
        pipe = Pipe.get(initial).load(store=store).request(store=store, clock=clock, sink=sink)
        await pipe.prepare(call=call, encode=encode)
        if pipe.skipped:
            return pipe.materialize()
        pipe.adopt().publish(store=store)
        await pipe.complete(log=log)
        return pipe.materialize()
