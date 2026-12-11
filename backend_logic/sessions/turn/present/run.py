from collections.abc import Callable

from backend_logic.sessions.turn.execute.contracts import TurnResult
from backend_logic.storage.files import FileStore

from .contracts import Input
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    store: FileStore,
    new_operation_id: Callable[[], str],
) -> TurnResult:
    """Source `_present_output("turn", retain=True)` (runner.py 3041-3096) with
    `_reader_turn` (2897-3036).

    Projects every beat for the controlled actor BEFORE anything is retained or presented,
    inside the caller's turn lock, then retains that projection in presentation.json and
    runs the presentation seam (`present.output`) on it. Never widens a viewer's audience.
    """
    # fmt: off
    pipe = (
        Pipe.get(initial)
            .prepare_scope()
                .index_receipts()
                    .project()
    )
    # fmt: on
    await pipe.present(store=store, new_operation_id=new_operation_id)
    return pipe.materialize()
