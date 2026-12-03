"""Public save composition; pure preparation precedes the named publication lock."""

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
                    .validate_preset_links()
                        .resolve_path(directory="scenarios", suffix=".json")
                            .encode_definition()
    )
    # fmt: on
    async with locks.named("scenario", initial.name):
        # fmt: off
        return (
            pipe
                .commit(store=store)
                    .materialize()
        )
        # fmt: on
