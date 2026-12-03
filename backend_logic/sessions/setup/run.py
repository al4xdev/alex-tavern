from collections.abc import Callable

from backend_logic.presentation.contracts import OutputFilter
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Input, Output, PresetLookup, SetupChangeLog
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
    presets: PresetLookup,
    log: SetupChangeLog,
    output_filter: OutputFilter,
    new_operation_id: Callable[[], str],
) -> Output:
    """Source `Runner.update_session_setup` (runner.py 3801-3875), under one session lock."""
    async with locks.session(initial.session_id):
        pipe = Pipe.get(initial).load(store=store)
        await pipe.validate_and_prepare(presets=presets)
        if pipe.changed:
            pipe.publish(store=store).record_log(log=log)
        await pipe.present(output_filter=output_filter, new_operation_id=new_operation_id)
        return pipe.materialize()
