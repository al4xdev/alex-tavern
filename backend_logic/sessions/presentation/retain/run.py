from backend_logic.conversation.contracts import BoundaryError
from backend_logic.storage.files import FileStore

from .contracts import Input
from .pipeline import Pipe


def run(initial: Input, *, store: FileStore) -> None:
    """Caller holds the session lock. Wraps any persistence/schema failure in BoundaryError
    without an operation id: nothing was retained, so there is nothing to retry. A turn is
    already committed when it is retained (Source runner.py 3069-3072)."""
    try:
        # fmt: off
        Pipe.get(initial).load_or_init(store=store).upsert_operation().write(store=store).materialize()
        # fmt: on
    except Exception as error:
        raise BoundaryError(
            "output", initial.operation, operation_id=None, committed=initial.operation == "turn"
        ) from error
