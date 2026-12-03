from backend_logic.storage.files import FileStore

from ...publish.contracts import Output, binding_failure
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input, *, store: FileStore) -> Output:
    """Caller owns session lock; the whole-input binding, then the shared frontier.

    A refused binding is reported as phase `binding` with nothing written. Write failures
    are the frontier's `PublicationError`/interrupt notes. This is NOT the whole turn or
    its post-commit observers.
    """
    pipe = Pipe.get(initial)
    try:
        pipe.confirm_binding()
    except Exception as error:
        raise binding_failure(initial.candidate) from error
    # fmt: off
    return (
        pipe.publish(store=store)
            .materialize()
    )
    # fmt: on
