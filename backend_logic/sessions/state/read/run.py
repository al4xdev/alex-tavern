from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..contracts import SessionId
from ..load.contracts import Output
from .pipeline import Pipe


async def run(initial: SessionId, *, store: FileStore, locks: LockRegistry) -> Output:
    # Source Runner.get_state owns the same session lock as mutations. Children
    # consume that ownership without attempting to reacquire a non-reentrant lock.
    async with locks.session(initial):
        # fmt: off
        return (
            Pipe.get(initial)
                .load(store=store)
                    .materialize()
        )
        # fmt: on
