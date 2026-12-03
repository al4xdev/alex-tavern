from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Input, Output
from .pipeline import Pipe


async def run(
    initial: Input, *, store: FileStore, assets: FileStore, locks: LockRegistry
) -> Output:
    pipe = Pipe.get(initial).validate_name(max_length=64)
    if pipe.container.name is None:
        raise RuntimeError("preset deletion requires normalized name before locking")
    async with locks.named("preset", pipe.container.name):
        # fmt: off
        (
            pipe
                .read_builtin(assets=assets)
                    .reject_builtin()
                        .read_current(store=store)
        )
        # fmt: on
        if pipe.container.current_read is None:
            raise RuntimeError("preset deletion requires completed current-record read")
        if pipe.container.current_read.record is None:
            pipe.mark_absent()
        else:
            pipe.admit_revision().remove_document(store=store)
        return pipe.materialize()
