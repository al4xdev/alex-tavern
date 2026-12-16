from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Input, Output, UndoLog
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
    log: UndoLog,
) -> Output:
    """Source `Runner.undo_turn` (runner.py 3161-3264), everything under one session lock.

    Refusals (binding, checkpoint, admission) raise before any write, as in the Source.
    """
    async with locks.session(initial.session_id):
        pipe = Pipe.get(initial).load(store=store).read_checkpoint(store=store).prepare()
        if pipe.settled:
            return pipe.materialize()
        await pipe.settle_candidate()
        pipe.admit().publish(store=store)
        await pipe.observe_commit()
        pipe.record(log=log)
        await pipe.present()
        return pipe.materialize()
