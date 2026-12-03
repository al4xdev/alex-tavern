from collections.abc import Callable

from backend_logic.conversation.contracts import BoundaryError
from backend_logic.presentation.contracts import OutputFilter
from backend_logic.storage.files import FileStore

from ..contracts import RetainablePayload
from .contracts import Input
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    output_filter: OutputFilter,
    new_operation_id: Callable[[], str],
) -> RetainablePayload:
    """Caller holds the session lock. Retains BEFORE filtering when requested."""
    pipe = Pipe.get(initial).assign_operation_id(new_operation_id=new_operation_id)
    retained_id = initial.operation_id if not initial.retain else None
    try:
        if initial.retain:
            pipe.retain(store=store)
            retained_id = pipe.operation_id
        pipe.select_texts()
        await pipe.transform(output_filter=output_filter)
        return pipe.render().materialize()
    except Exception as error:
        raise BoundaryError(
            "output", initial.operation, operation_id=retained_id, committed=False
        ) from error
