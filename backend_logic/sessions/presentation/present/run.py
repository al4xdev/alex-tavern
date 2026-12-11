from collections.abc import Callable

from backend_logic.conversation.contracts import BoundaryError
from backend_logic.storage.files import FileStore

from ..contracts import RetainablePayload
from .contracts import Input
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    new_operation_id: Callable[[], str],
) -> RetainablePayload:
    """Caller holds the session lock. Retains BEFORE presenting when requested, so a
    failing presentation run leaves the canonical payload for `presentation.retry`.

    Source `_present_output` (runner.py 3041-3096): only a turn presentation follows a
    commit of its own (also on retry), so its BoundaryError says `committed=True` and the
    caller must not replay the turn; suggestions and openings committed nothing.
    """
    committed = initial.operation == "turn"
    pipe = Pipe.get(initial).assign_operation_id(new_operation_id=new_operation_id)
    retained_id = initial.operation_id if not initial.retain else None
    try:
        if initial.retain:
            pipe.retain(store=store)
            retained_id = pipe.operation_id
        await pipe.present()
        return pipe.materialize()
    except Exception as error:
        raise BoundaryError(
            "output", initial.operation, operation_id=retained_id, committed=committed
        ) from error
