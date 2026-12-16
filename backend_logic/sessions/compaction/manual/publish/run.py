from backend_logic.storage.files import FileStore

from ....publish.contracts import Announce, Output, binding_failure
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input, *, store: FileStore, announce: Announce) -> Output:
    """Caller owns the session lock. A refused binding writes nothing (phase `binding`);
    write failures come from the shared frontier, which never unlinks a checkpoint."""
    pipe = Pipe.get(initial)
    try:
        pipe.confirm_binding()
    except Exception as error:
        raise binding_failure(initial.candidate) from error
    # fmt: off
    return (
        pipe.publish(store=store, announce=announce)
            .materialize()
    )
    # fmt: on
