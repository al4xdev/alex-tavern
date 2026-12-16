from collections.abc import Callable

from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import CommandLog, Executed, Input
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
    new_operation_id: Callable[[], str],
    log: CommandLog,
) -> Executed:
    """Source `Runner.execute_command` (runner.py 784-862): one command under the session lock.

    Order: command resolution (`command_not_found`) before the lock; then the session
    (`session_not_found`), the `command_input` record, request admission and the handler
    (CommandError or any other failure, recorded as an error `command_result`). The command
    reads a freshly loaded state and writes nothing to the session.
    """
    pipe = Pipe.get(initial).resolve()
    async with locks.session(initial.session_id):
        # fmt: off
        (
            pipe.load(store=store)
                .open_operation(new_operation_id=new_operation_id)
                    .record_input(log=log)
        )
        # fmt: on
        await pipe.invoke(log=log)
        return pipe.record_success(log=log).materialize()
