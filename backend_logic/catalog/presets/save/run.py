from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Clock, Input, Output, PresetResultError
from .pipeline import Pipe


async def run(
    initial: Input, *, store: FileStore, assets: FileStore, locks: LockRegistry, clock: Clock
) -> Output:
    # fmt: off
    pipe = (
        Pipe
            .get(initial)
                .validate_name(max_length=64)
                    .admit_character()
    )
    # fmt: on
    if pipe.container.name is None:
        raise RuntimeError("preset save requires normalized identity before locking")
    async with locks.named("preset", pipe.container.name):
        # fmt: off
        (
            pipe
                .read_builtin(assets=assets)
                    .reject_builtin()
                        .read_current(store=store)
        )
        # fmt: on
        if initial.avatar is None:
            pipe.retain_avatar()
        else:
            pipe.admit_avatar()
        # fmt: off
        (
            pipe
                .read_time(clock=clock)
                    .admit_write(initial_revision=1)
                        .prepare_record(schema_version=1)
                            .encode_record()
                                .prepare_owner_view()
                                    .resolve_path(directory="presets", suffix=".json")
                                        .commit(store=store)
        )
        # fmt: on
        try:
            return pipe.materialize()
        except Exception as error:
            if pipe.container.receipt is None:
                raise
            raise PresetResultError(pipe.container.receipt) from error
