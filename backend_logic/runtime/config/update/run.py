from _thread import RLock

from backend_logic.storage.files import FileStore, JsonValue

from ..providers.contracts import Registry
from .contracts import Effects, Output, UpdateError
from .pipeline import Pipe


def run(
    initial: dict[str, JsonValue], *, store: FileStore, registry: Registry, lock: RLock
) -> Output:
    # The HTTP/consumer boundary admits object shape before calling this entrypoint.
    with lock:
        pipe = Pipe.get(initial)
        try:
            # fmt: off
            (
                pipe
                    .load_current(store=store, registry=registry, lock=lock)
                        .merge_submission(registry=registry)
                            .save_replacement(store=store, registry=registry, lock=lock)
            )
            # fmt: on
            pipe.container.stage = "result"
            return pipe.materialize()
        except Exception as error:
            raise UpdateError(
                pipe.container.stage,
                pipe.container.completed,
                Effects(pipe.container.creation_receipt, pipe.container.replacement_receipt),
            ) from error
