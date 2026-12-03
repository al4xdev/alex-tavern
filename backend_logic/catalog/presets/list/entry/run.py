from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..contracts import Candidate
from .contracts import Output
from .pipeline import Pipe


async def run(
    initial: Candidate, *, store: FileStore, assets: FileStore, locks: LockRegistry
) -> Output:
    # fmt: off
    pipe = (
        Pipe
            .get(initial)
                .validate_name(max_length=64)
                    .confirm_source_identity()
    )
    # fmt: on
    if pipe.container.name is None:
        raise RuntimeError("list entry requires admitted name before locking")
    async with locks.named("preset", pipe.container.name):
        # fmt: off
        return (
            pipe
                .read_record(store=store, assets=assets)
                    .project_summary()
                        .materialize()
        )
        # fmt: on
