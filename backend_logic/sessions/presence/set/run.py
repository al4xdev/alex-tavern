from collections.abc import Callable

from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Clock, Input, Output, PresenceChangeLog
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
    clock: Clock,
    new_edit_id: Callable[[], str],
    log: PresenceChangeLog,
) -> Output:
    """Source `Runner.set_presence` (runner.py 3747-3799), under one session lock."""
    async with locks.session(initial.session_id):
        # fmt: off
        return (
            Pipe.get(initial)
                .load(store=store)
                    .admit_and_reconcile()
                        .prepare(clock=clock, new_edit_id=new_edit_id)
                            .publish(store=store)
                                .record_log(log=log)
                                    .materialize()
        )
        # fmt: on
