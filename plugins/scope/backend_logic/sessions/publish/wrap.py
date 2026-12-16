from typing import Protocol

from backend_logic.extensions.scope.operation import published

from backend_logic.sessions.publish.contracts import Announce, Input, Output, Write
from backend_logic.storage.files import FileStore


def _core_default(write: Write) -> None:
    """Stands for the core run's own `announce` default; never called."""
    raise AssertionError(f"core default announce placeholder called for {write}")


class Publish(Protocol):
    def __call__(self, initial: Input, *, store: FileStore, announce: Announce = ...) -> Output: ...


def wrap(original_run: Publish) -> Publish:
    def run(initial: Input, *, store: FileStore, announce: Announce = _core_default) -> Output:
        # Forward `announce` only when the caller passed one, so the core keeps its default.
        if announce is _core_default:
            output = original_run(initial, store=store)
        else:
            output = original_run(initial, store=store, announce=announce)
        published(output.state)
        return output

    return run
