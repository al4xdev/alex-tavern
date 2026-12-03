from collections.abc import Callable

from backend_logic.presentation.contracts import OutputFilter
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import AfterCommit, BeforeCommit, Input, Output, UndoLog
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
    before_commit: BeforeCommit,
    after_commit: AfterCommit,
    log: UndoLog,
    output_filter: OutputFilter,
    new_operation_id: Callable[[], str],
) -> Output:
    """Source `Runner.undo_turn` (runner.py 3161-3264), everything under one session lock.

    Refusals (binding, checkpoint, admission) raise before any write, as in the Source.
    """
    async with locks.session(initial.session_id):
        pipe = Pipe.get(initial).load(store=store).read_checkpoint(store=store).prepare()
        if pipe.settled:
            return pipe.materialize()
        await pipe.before_commit(hook=before_commit)
        pipe.admit().publish(store=store)
        await pipe.after_commit(hook=after_commit, log=log)
        await pipe.present(output_filter=output_filter, new_operation_id=new_operation_id)
        return pipe.materialize()
