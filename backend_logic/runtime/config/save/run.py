from _thread import RLock

from backend_logic.storage.files import FileStore, JsonValue

from ..providers.contracts import Registry
from .contracts import ConfigResultError, Output
from .pipeline import Pipe


def run(initial: JsonValue, *, registry: Registry, store: FileStore, lock: RLock) -> Output:
    # Same owner lock must protect load/update/runtime replacement; reentrancy is intentional.
    with lock:
        # fmt: off
        pipe = (
            Pipe
                .get(initial)
                    .decode_config(registry=registry)
                        .encode_config()
                            .commit(store=store, relative_path="config.json")
        )
        # fmt: on
        try:
            return pipe.materialize()
        except Exception as error:
            if pipe.container.receipt is None:
                raise
            raise ConfigResultError(pipe.container.receipt) from error
