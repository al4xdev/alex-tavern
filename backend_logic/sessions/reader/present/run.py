from backend_logic.conversation.contracts import BoundaryError
from backend_logic.presentation.contracts import OutputContext, OutputFilter

from ..contracts import ReaderState
from .pipeline import Pipe


async def run(
    initial: ReaderState, *, output_filter: OutputFilter, context: OutputContext
) -> ReaderState:
    pipe = Pipe.get(initial).select_texts()
    try:
        await pipe.transform(output_filter=output_filter, context=context)
        return pipe.render().materialize()
    except Exception as error:
        # Source state reads are not retained operations; cancellation is not Exception.
        raise BoundaryError("output", "state", operation_id=None, committed=False) from error
