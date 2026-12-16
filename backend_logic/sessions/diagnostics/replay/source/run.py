from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Input, Source
from .pipeline import Pipe


async def run(initial: Input, *, store: FileStore, locks: LockRegistry) -> Source:
    """Caller holds the session lock and has confirmed the session exists."""
    pipe = Pipe.get(initial)
    if initial.archived is not None:
        # fmt: off
        return (
            pipe.take_archive()
                .decode(kind="archive")
                    .materialize()
        )
        # fmt: on
    await pipe.read_log(store=store, locks=locks)
    # fmt: off
    return (
        pipe.select_occurrence()
            .decode(kind="log")
                .materialize()
    )
    # fmt: on
