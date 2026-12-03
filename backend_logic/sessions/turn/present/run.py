from collections.abc import Callable

from backend_logic.presentation.contracts import OutputFilter
from backend_logic.sessions.turn.execute.contracts import TurnResult

from .contracts import Input
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    output_filter: OutputFilter,
    new_operation_id: Callable[[], str],
) -> TurnResult:
    """Source `_present_output("turn")` (runner.py 3041-3096) with `_reader_turn` (2897-3036).

    Projects every beat for the controlled actor BEFORE engine.output, inside the
    caller's turn lock. Never widens a viewer's audience.
    """
    # fmt: off
    pipe = (
        Pipe.get(initial)
            .prepare_scope()
                .index_receipts()
                    .project()
    )
    # fmt: on
    await pipe.present(output_filter=output_filter, new_operation_id=new_operation_id)
    return pipe.materialize()
