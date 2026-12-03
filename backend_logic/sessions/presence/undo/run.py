from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Input, Output, PresenceUndoLog
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
    log: PresenceUndoLog,
) -> Output:
    """Source `Runner.undo_last_presence_edit` (runner.py 3877-3936), under one lock."""
    async with locks.session(initial.session_id):
        pipe = Pipe.get(initial).load(store=store).prepare(log=log)
        if pipe.settled:
            return pipe.materialize()
        return pipe.publish(store=store).record_log(log=log).materialize()
