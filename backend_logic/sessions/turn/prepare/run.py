from collections.abc import Callable

from ..input.contracts import InputFilter, InputObserver
from .contracts import Input, PreparedInput
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    input_filter: InputFilter,
    observer: InputObserver,
    new_operation_id: Callable[[], str],
) -> PreparedInput:
    """Caller keeps the session lock through the future whole-input operation.

    Raw check/load preceded this child. No lock handoff, state write, compaction,
    narrative generation or acceptance here. Private hook mutations stay isolated.
    """
    # fmt: off
    pipe = Pipe.get(initial).isolate()
    await pipe.resolve_input(
        input_filter=input_filter, observer=observer, new_operation_id=new_operation_id,
    )
    return (
        pipe.capture_anchor()
            .collect_records()
                .materialize()
    )
    # fmt: on
