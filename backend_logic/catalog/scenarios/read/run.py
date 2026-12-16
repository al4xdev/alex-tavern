"""Public mutable-scenario read; the lock is visible and shared with save/delete."""

from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Input, Output
from .pipeline import Pipe


async def run(initial: Input, *, store: FileStore, locks: LockRegistry) -> Output:
    # fmt: off
    pipe = (
        Pipe
            .get(initial)
                .validate_name()
                    .resolve_path(directory="scenarios", suffix=".json")
    )
    # fmt: on
    async with locks.named("scenario", initial.name):
        # fmt: off
        return (
            pipe
                .read_document(store=store)
                    .decode_definition()
                        .materialize()
        )
        # fmt: on
